"""``server.json`` lists the MCP server in the MCP Registry, which accepts it only when it matches the PyPI release.

Clients build the launch command from it. VS Code, for a PyPI package, runs
``uvx <runtimeArguments> --index-url <registryBaseUrl> <identifier>@<version> <packageArguments>``
(``src/vs/platform/mcp/common/mcpManagementService.ts`` in microsoft/vscode), and the
registry always sets ``registryBaseUrl`` to ``https://pypi.org``. So:

- the server must start from the package's own command, ``webrouter``, hence ``webrouter mcp``;
- ``--with webrouter[mcp]`` brings in the server's extra, pinned to this release;
- ``--python`` matches ``requires-python``: uvx otherwise resolves with the first Python it
  finds, and fails on a 3.9 default when the request names an extra;
- ``--index https://pypi.org/simple`` comes first, since ``--index-url https://pypi.org`` alone
  is not a package index and uv finds nothing there.
"""

import json
import re
import tomllib
from pathlib import Path

from web_router import __version__
from web_router.constants_cli import CLI_MCP_COMMAND

ROOT = Path(__file__).resolve().parents[1]
SERVER = json.loads((ROOT / "server.json").read_text())
PACKAGE = SERVER["packages"][0]
PROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]


def _named(name: str) -> str:
    values = [arg["value"] for arg in PACKAGE["runtimeArguments"] if arg.get("name") == name]
    assert len(values) == 1, f"server.json should pass {name} exactly once"
    return values[0]


def _args(arguments: list[dict[str, str]]) -> list[str]:
    out: list[str] = []
    for arg in arguments:
        out += [arg["name"], arg["value"]] if arg["type"] == "named" else [arg["value"]]
    return out


def vscode_command() -> list[str]:
    """The command VS Code builds from this entry, as its registry install does."""
    return [
        PACKAGE["runtimeHint"],
        *_args(PACKAGE["runtimeArguments"]),
        "--index-url",
        PACKAGE["registryBaseUrl"],
        f"{PACKAGE['identifier']}@{PACKAGE['version']}",
        *_args(PACKAGE.get("packageArguments", [])),
    ]


def test_versions_match_the_release() -> None:
    """A release bumps ``_version.py``; the registry entry must name that same version, or it points at an older one."""
    assert SERVER["version"] == __version__
    assert PACKAGE["version"] == __version__
    assert _named("--with") == f"webrouter[mcp]=={__version__}"


def test_package_is_this_distribution() -> None:
    assert PACKAGE["identifier"] == PROJECT["name"]
    assert PROJECT["name"] in PROJECT["scripts"], "uvx <identifier> runs the script named after the package"


def test_vscode_runs_the_mcp_server_on_the_python_the_package_needs() -> None:
    assert vscode_command() == [
        "uvx",
        "--python",
        PROJECT["requires-python"],
        "--index",
        "https://pypi.org/simple",
        "--with",
        f"webrouter[mcp]=={__version__}",
        "--index-url",
        "https://pypi.org",
        f"webrouter@{__version__}",
        CLI_MCP_COMMAND,
    ]


def test_readme_proves_ownership() -> None:
    """The registry checks the PyPI description, built from the README, for an ``mcp-name:`` line with this name."""
    names = re.findall(r"mcp-name: (\S+?)(?:\s|-->|$)", (ROOT / "README.md").read_text())
    assert names == [SERVER["name"]]


def test_description_fits_the_registry() -> None:
    assert 1 <= len(SERVER["description"]) <= 100
