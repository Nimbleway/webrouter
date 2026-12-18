# Standalone compatibility check

`make standalone` checks that the library works on its own, as a user installs it: the built wheel in a
clean environment, with no checkout, credentials, network or server around it. Every pull request runs it
(`.github/workflows/standalone.yml`, on the oldest and the newest supported Python).

## What it does

1. Builds the wheel and installs it alone into a fresh venv in a temporary directory outside the checkout.
2. Runs the probes there, each with only `PATH`, `LANG` and an empty `HOME` in its environment, and a guard
   (`probes/netguard.py`, loaded through a `.pth` file) that refuses and logs every network connection:
   - `probes/direct.py`: sync and async calls, a fallback and a failure on in-memory providers registered
     through the public registry, a call under a `Budget`, the keyless `auto` chains and the framework
     integrations' imports.
   - `probes/surface.py`: the public API, every name in `web_router.__all__` with its members.
   - The CLI: `--version`, `providers` (the keyless backends) and a call it refuses before sending.
3. Installs `webrouter[mcp]` into a second venv and, through `probes/mcp_stdio.py`, starts `web-router-mcp`
   over stdio, completes the handshake, lists the tools, calls `budget_status` and reads the capabilities.

## What fails it

Always: a Gateway or server package (SQL, migrations, a web framework) in the wheel's dependencies or either
venv, `web_router_gateway` importable or shipped, a database or server module loaded by a direct call, the
network guard not loaded, any network attempt, any file written under `HOME` or the working directory, MCP
capabilities whose keyless chains differ from the library's, or a probe or CLI call that did not answer as
expected.

Against `baseline.json`: a public name or member removed, a new base dependency, an extra, entry point or
MCP tool removed, or a different error type or framework import outcome. Additions are listed as notes and
pass without a baseline change.

## After a deliberate change

Rewrite the baseline and commit it with the change, so the review shows what moved:

```bash
make standalone ARGS=--update-baseline
```

`ARGS="--python 3.13"` picks the interpreter for the clean venvs, and `ARGS="--wheel dist/<file>.whl"`
checks a wheel already built. The JSON report, with the dependencies, the API and every probe's output, is
written to `build/standalone/report.json` (a CI artifact), also when a run stops early. The check runs on
Linux and macOS; it does not support Windows. Parameters are compared by name, so a parameter that loses its
default or becomes keyword-only is not caught.
