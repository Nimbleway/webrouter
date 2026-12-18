"""The standalone compatibility check: the built wheel, installed outside the checkout, used with nothing else.

Run it with ``make standalone``. It builds the wheel, installs it alone into a fresh venv in a temporary
directory, and there makes direct sync and async calls, a fallback and a failure on in-memory providers,
reads the keyless chains, imports the framework integrations and runs the CLI. A second venv installs the
``mcp`` extra and completes a stdio handshake and tool calls. Every process starts with no credentials, an
empty HOME and a guard that refuses and logs any network connection. ``compare.py`` judges the run;
``--update-baseline`` rewrites ``baseline.json`` after a deliberate change. See ``README.md``.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

from tests.standalone import envs
from tests.standalone.compare import against_baseline, invariants, project

BASELINE = Path(__file__).resolve().parent / "baseline.json"
DEFAULT_REPORT = envs.ROOT / "build" / "standalone" / "report.json"
API_SLOT = "<public API, one name per line>"


def _probe(python: Path, probes: Path, name: str, env: dict[str, str], work: Path) -> Any:
    result = envs.run([str(python), "-E", "-s", "-B", str(probes / f"{name}.py")], env, work)
    if result.returncode != 0:
        raise RuntimeError(f"probe {name} failed ({result.returncode}):\n{result.stderr}")
    return json.loads(result.stdout)


def last_json(text: str) -> dict[str, Any]:
    """The JSON object on the last non-empty line of ``text``, or ``{}``: a warning printed above it is ignored."""
    lines = [line for line in text.splitlines() if line.strip()]
    try:
        value = json.loads(lines[-1]) if lines else {}
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _cli(venv: Path, env: dict[str, str], work: Path) -> dict[str, Any]:
    webrouter = str(envs.bin_dir(venv) / "webrouter")
    version = envs.run([webrouter, "--version"], env, work)
    providers = envs.run([webrouter, "providers"], env, work)
    refused = envs.run([webrouter, "search", "standalone check", "--provider", "no-such-backend"], env, work)
    keyless = last_json(providers.stdout).get("keyless", {}) if providers.returncode == 0 else {}
    error = (last_json(refused.stderr).get("error") or {}).get("type")
    return {
        "version": {"ok": version.returncode == 0 and version.stdout.startswith("webrouter "), "out": version.stdout},
        "providers": {"ok": bool(keyless.get("search") and keyless.get("extract")), "keyless": keyless},
        "refused": {"ok": refused.returncode == 2 and bool(error), "exit": refused.returncode, "error": error},
    }


def observe(python: str, wheel: Path | None, root: Path) -> dict[str, Any]:
    """Everything one run sees, built and installed under ``root``."""
    home, work, net_log = root / "home", root / "work", root / "network.log"
    home.mkdir()
    work.mkdir()
    probes = envs.copy_probes(work)
    wheel = wheel or envs.build_wheel(root / "wheel")
    venvs = {"base": root / "base", "mcp": root / "mcp"}
    base = envs.make_venv(venvs["base"], python, str(wheel))
    env = envs.scrubbed_env(venvs["base"], home, net_log)
    observed = {
        "wheel": envs.wheel_facts(wheel),
        "venvs": {name: str(path.resolve()) for name, path in venvs.items()},
        "direct": _probe(base, probes, "direct", env, work),
        "api": _probe(base, probes, "surface", env, work)["api"],
        "cli": _cli(venvs["base"], env, work),
    }
    mcp = envs.make_venv(venvs["mcp"], python, f"webrouter[mcp] @ {wheel.resolve().as_uri()}")
    observed["mcp"] = _probe(mcp, probes, "mcp_stdio", envs.scrubbed_env(venvs["mcp"], home, net_log), work)
    observed["network"] = net_log.read_text(encoding="utf-8").splitlines() if net_log.exists() else []
    state = envs.files_under(home) + [path for path in envs.files_under(work) if not path.startswith(f"probes{os.sep}")]
    observed["state"] = state
    return observed


def write_baseline(observed: dict[str, Any], path: Path = BASELINE) -> None:
    """One public name per line, so a review sees exactly which names and members changed."""
    kept = project(observed)
    lines = [f"    {json.dumps(name)}: {json.dumps(members)}" for name, members in sorted(kept["api"].items())]
    text = json.dumps({**kept, "api": API_SLOT}, indent=2, sort_keys=True)
    api = "{\n" + ",\n".join(lines) + "\n  }" if lines else "{}"
    path.write_text(text.replace(json.dumps(API_SLOT), api) + "\n", encoding="utf-8")


def judge(observed: dict[str, Any], update: bool, path: Path = BASELINE) -> tuple[list[str], list[str]]:
    failures = invariants(observed)
    if update and not failures:
        write_baseline(observed, path)
        return [], ["baseline.json rewritten"]
    baseline = json.loads(path.read_text(encoding="utf-8"))
    changed, notes = against_baseline(baseline, observed)
    return failures + changed, notes


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--python", default="3.11", help="interpreter for the clean venvs (default: 3.11)")
    parser.add_argument("--wheel", type=Path, help="check this wheel instead of building one")
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT, help="where to write the JSON report")
    parser.add_argument("--update-baseline", action="store_true", help="rewrite baseline.json from this run")
    args = parser.parse_args(argv)
    try:
        with tempfile.TemporaryDirectory(prefix="webrouter-standalone-") as root:
            observed = observe(args.python, args.wheel, Path(root).resolve())
        failures, notes = judge(observed, args.update_baseline)
    except Exception as error:  # still write the report CI keeps, holding what went wrong
        observed, failures, notes = {}, [f"the run stopped: {type(error).__name__}: {error}"], []
    args.report.parent.mkdir(parents=True, exist_ok=True)
    report = {"failures": failures, "notes": notes, "observed": observed}
    args.report.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    for line in notes:
        print(f"note: {line}")
    for line in failures:
        print(f"FAIL: {line}")
    print(f"standalone check {'failed' if failures else 'passed'}; report: {args.report}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
