"""Start the real Gateway in a process of its own on an empty PostgreSQL database, and call it over REST."""

from __future__ import annotations

import json
import signal
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NamedTuple

import httpx
from benchmarks.gateway.drive import Call
from benchmarks.gateway.gateway_child import BACKEND, OUT, TIMED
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


@dataclass
class Gateway:
    url: str
    tokens: list[str]
    process: subprocess.Popen[str]
    out: Path

    def stop(self) -> dict[str, Any]:
        """Stop it cleanly and return what it timed."""
        self.process.send_signal(signal.SIGTERM)
        code = self.process.wait(timeout=60)
        if code != 0:
            raise RuntimeError(f"the Gateway exited with {code}")
        found: dict[str, Any] = json.loads(self.out.read_text())
        return found

    def caller(self, client: httpx.AsyncClient) -> Call:
        headers = [{"Authorization": f"Bearer {token}"} for token in self.tokens]

        async def call(n: int) -> str:
            body = {"query": f"q{n}", "provider": BACKEND}
            try:
                sent = await client.post(f"{self.url}/v1/search", json=body, headers=headers[n % len(headers)])
            except httpx.TransportError as error:
                return type(error).__name__
            return str(sent.status_code)

        return call


@contextmanager
def gateway(database: str, setup: Setup) -> Iterator[Gateway]:
    """Migrate ``database``, mint the keys and serve on free local ports; killed on the way out if still running."""
    with tempfile.TemporaryDirectory() as name:
        folder = Path(name)
        config, out, errors = folder / "gateway.yaml", folder / "timings.json", folder / "stderr"
        teams = [f"team-{n}" for n in range(setup.teams)]
        lines = "\n".join(f"  - {{ id: {team}, budgets: [{{ limit_usd: 1000000, period: day }}] }}" for team in teams)
        config.write_text(CONFIG.format(database=DATABASE, key=KEY, backend=BACKEND, teams=lines))
        own = {"WEB_ROUTER_GATEWAY_CONFIG": str(config), DATABASE: database, KEY: "made-up"}
        env = _env(folder / "data", **own, **{OUT: str(out), TIMED: str(int(setup.timed))})
        with open_store(load_config(str(config)).config, migrate_schema=True, environ=env) as store:
            tokens = [create_virtual_key(store.engine, team=team).token for team in teams]
        command = [sys.executable, "-m", "benchmarks.gateway.gateway_child", "up"]
        with errors.open("w") as stderr:  # the access log goes nowhere: a pipe nobody reads would stop the Gateway
            process = subprocess.Popen(command, env=env, stdout=subprocess.DEVNULL, stderr=stderr, text=True)
        try:
            _wait_ready(env, process)
            yield Gateway(f"http://127.0.0.1:{env['WEB_ROUTER_GATEWAY_PORT']}", tokens, process, out)
        except BaseException:
            print(errors.read_text()[-2000:], file=sys.stderr)
            raise
        finally:
            process.kill()  # does nothing once it has stopped
            process.wait()
