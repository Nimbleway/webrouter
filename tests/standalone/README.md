# Standalone compatibility check

`make standalone` checks that the library works on its own, as a user installs it: the built wheel in a
clean environment, with no checkout, credentials, network or server around it. Every push and pull request runs it
(`.github/workflows/standalone.yml`, on the oldest and the newest supported Python), called from CI, so a
failure fails the required `CI` check.

## What it does

1. Builds the wheel and installs it alone into a fresh venv in a temporary directory outside the checkout.
2. Runs the probes there, each with only `PATH`, `LANG` and an empty `HOME` in its environment, and a guard
   (`probes/netguard.py`, loaded through a `.pth` file) that refuses and logs every socket connect, send to an address
   (UDP `sendto`, `sendmsg`) and name lookup (`getaddrinfo`, `gethostbyname*`, `gethostbyaddr`); Unix sockets
   stay open, and a C extension opening its own sockets is not seen:
   - `probes/direct.py`: sync and async calls, a fallback and a failure on in-memory providers registered
     through the public registry, a call under a `Budget`, the keyless `auto` chains and the framework
     integrations' imports.
   - The CLI: `--version`, `providers` (the keyless backends) and a call it refuses before sending.
3. Installs `webrouter[mcp]` into a second venv and, through `probes/mcp_stdio.py`, starts `web-router-mcp`
   over stdio, completes the handshake, lists the tools, calls `budget_status` and reads the capabilities.

## What fails it

Always: a Gateway or server package (SQL, migrations, a web framework) in the wheel's dependencies or either
venv, `web_router_gateway` importable or shipped, a database or server module loaded by a direct call, the
network guard not loaded, any network attempt, any file written under `HOME` or the working directory, MCP
capabilities whose keyless chains differ from the library's, or a probe or CLI call that did not answer as
expected.

Against `baseline.json`: a new base dependency, an extra, entry point or MCP tool removed, or a different
error type or framework import outcome. Additions are listed as notes and pass without a baseline change.

Against the base commit: a breaking change to the public API (a name or parameter removed, a parameter that
loses its default or changes kind, ...), found by [`griffe check`](https://mkdocstrings.github.io/griffe/)
on the source. Locally the base is `git merge-base origin/main HEAD`, and `API_BASE=` skips the diff. In CI,
`api_base.py` picks it: a pull request is diffed against the base it merges into, a push against the branch
before it. A change marked breaking the Conventional Commits way skips the diff on both: a pull request
whose title has `!` before the colon (`feat!: ...`, `fix(search)!: ...`), or a push carrying a commit
message with such a header or a `BREAKING CHANGE:` footer, as the squash or merge commit of that pull
request does. A `!:` elsewhere in a title does not count. Editing a title starts no new run: mark it before
you push, or push again after. A push whose previous tip is gone (a force push) is diffed from its last
commit's parent.

## After a deliberate change

After a deliberate dependency, extra, entry point, tool or error change, rewrite the baseline and commit it
with the change, so the review shows what moved:

```bash
make standalone ARGS=--update-baseline
```

`ARGS="--python 3.13"` picks the interpreter for the clean venvs. The JSON report, with the dependencies and every probe's output, is
written to `build/standalone/report.json` (a CI artifact), also when a run stops early. The check runs on
Linux and macOS; it does not support Windows.
