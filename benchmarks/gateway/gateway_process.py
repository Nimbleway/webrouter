"""Start the real Gateway in processes of its own on an empty PostgreSQL database, and call it over REST."""

from __future__ import annotations

import json
import signal
import subprocess
import sys
import tempfile
from collections.abc import AsyncIterator, Iterator
from contextlib import AsyncExitStack, ExitStack, asynccontextmanager, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NamedTuple

import httpx
from benchmarks.gateway.drive import Call
from benchmarks.gateway.gateway_child import BACKEND, OUT, TIMED
from benchmarks.gateway.timing import Histogram
from tests.gateway.server.test_up import _env, _wait_ready

from web_router_gateway.auth import create_virtual_key
from web_router_gateway.config import load_config
from web_router_gateway.storage.store import open_store

DATABASE, KEY = "GW_LOAD_DATABASE", "GW_LOAD_KEY"
CONFIG = """\
database: {{ url: "env:{database}" }}
credentials: [{{ id: {backend}, vendor: {backend}, values: {{ api_key: "env:{key}" }} }}]
credential_sets: [{{ id: shared, members: [{backend}] }}]
teams:
{teams}
policy: {{ default: {{ unpriced: "flat:0.001" }} }}
"""


class Setup(NamedTuple):
    teams: int = 1
    """Each has one key and one daily budget; calls take the teams in turn."""
    timed: bool = True
    processes: int = 1
    """Calls take these in turn too, so with as many teams as processes each team stays on one."""


@dataclass
class Process:
    url: str
    process: subprocess.Popen[str]
    out: Path

    def stop(self) -> dict[str, Any]:
        """Stop it cleanly and return what it wrote."""
        self.process.send_signal(signal.SIGTERM)
        code = self.process.wait(timeout=60)
        if code != 0:
            raise RuntimeError(f"the Gateway exited with {code}")
        found: dict[str, Any] = json.loads(self.out.read_text())
        return found


@dataclass
class Gateway:
    tokens: list[str]
    processes: list[Process]

    def stop(self) -> dict[str, Any]:
        """Stop every process and return what they timed: one set of percentiles, and each one's processor time."""
        found = [process.stop() for process in self.processes]
        row: dict[str, Any] = {"gateway_cpu_s": [each["gateway_cpu_s"] for each in found]}
        for name in ("sql_ms", "ledger_ms"):
            timings = Histogram()
            for each in found:
                timings.merge(each[name])
            row[name] = timings.summary()
        return row

    def forget_warm_up(self) -> None:
        for each in self.processes:
            each.process.send_signal(signal.SIGUSR1)

    def caller(self, free: list[httpx.AsyncClient]) -> Call:
        """Each open call takes a client of its own from ``free``, the one used last first."""
        urls = [f"{each.url}/v1/search" for each in self.processes]
        headers = [{"Authorization": f"Bearer {token}"} for token in self.tokens]

        async def call(n: int) -> str:
            body = {"query": f"q{n}", "provider": BACKEND}
            client = free.pop()
            try:
                sent = await client.post(urls[n % len(urls)], json=body, headers=headers[n % len(headers)])
            except httpx.TransportError as error:
                return type(error).__name__
            finally:
                free.append(client)
            return str(sent.status_code)

        return call


@asynccontextmanager
async def clients(count: int) -> AsyncIterator[list[httpx.AsyncClient]]:
    """A client for each open call. One client for all looks through its every connection twice per call, so a sender
    with 200 open calls, as after a short stall, sends about 110 a second and never catches up."""
    limits = httpx.Limits(keepalive_expiry=2)  # below the server's 5 s, so it never closes one a call is about to use
    context = httpx.create_ssl_context()  # shared, since making one is slow
    async with AsyncExitStack() as opened:
        made = [httpx.AsyncClient(limits=limits, timeout=60, trust_env=False, verify=context) for _ in range(count)]
        yield [await opened.enter_async_context(client) for client in made]


@contextmanager
def gateway(database: str, setup: Setup) -> Iterator[Gateway]:
    """Migrate ``database``, mint the keys and serve on free local ports; killed on the way out if still running."""
    with tempfile.TemporaryDirectory() as name, ExitStack() as running:
        folder = Path(name)
        config = folder / "gateway.yaml"
        teams = [f"team-{n}" for n in range(setup.teams)]
        lines = "\n".join(f"  - {{ id: {team}, budgets: [{{ limit_usd: 1000000, period: day }}] }}" for team in teams)
        config.write_text(CONFIG.format(database=DATABASE, key=KEY, backend=BACKEND, teams=lines))
        own = {"WEB_ROUTER_GATEWAY_CONFIG": str(config), DATABASE: database, KEY: "made-up"}
        env = {**own, TIMED: str(int(setup.timed))}
        with open_store(load_config(str(config)).config, migrate_schema=True, environ=_env(folder, **env)) as store:
            tokens = [create_virtual_key(store.engine, team=team).token for team in teams]
        served = [running.enter_context(_process(folder / f"process-{n}", env)) for n in range(setup.processes)]
        yield Gateway(tokens, served)


@contextmanager
def _process(folder: Path, extra: dict[str, str]) -> Iterator[Process]:
    folder.mkdir()
    out, errors = folder / "timings.json", folder / "stderr"
    env = _env(folder / "data", **extra, **{OUT: str(out)})
    command = [sys.executable, "-m", "benchmarks.gateway.gateway_child", "up"]
    with errors.open("w") as stderr:  # the access log goes nowhere: a pipe nobody reads would stop the Gateway
        process = subprocess.Popen(command, env=env, stdout=subprocess.DEVNULL, stderr=stderr, text=True)
    try:
        _wait_ready(env, process)
        yield Process(f"http://127.0.0.1:{env['WEB_ROUTER_GATEWAY_PORT']}", process, out)
    except BaseException:
        print(errors.read_text()[-2000:], file=sys.stderr)
        raise
    finally:
        process.kill()  # does nothing once it has stopped
        process.wait()
