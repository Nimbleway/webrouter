"""``plugin.json`` and ``mcp.json`` make the repo root an Agent Plugins 1.0.0 plugin (GitHub Copilot and others).

awesome-copilot lists it only while ``plugin.json`` names the version being
submitted, so a release must bump it with ``_version.py``. The plugin starts the
MCP server through uvx from PyPI, not from a clone, so ``mcp.json`` must name
this package's server script with its extra and a Python it supports: uvx
otherwise takes the first Python it finds and fails on a 3.9 default.
"""

import json
import tomllib
from pathlib import Path

import jsonschema
import pytest

from web_router import __version__

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = json.loads((ROOT / "plugin.json").read_text())
MCP = json.loads((ROOT / "mcp.json").read_text())
PROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
SCHEMAS = "https://agent-plugins.org/schemas/1.0.0"
# Copies of the published schemas: both forbid keys they do not name.
SCHEMA_DIR = ROOT / "tests" / "data" / "agent_plugins"


@pytest.mark.parametrize(("document", "schema"), [(PLUGIN, "plugin.schema.json"), (MCP, "mcp.schema.json")])
def test_files_match_the_agent_plugins_schemas(document: dict[str, object], schema: str) -> None:
    jsonschema.Draft202012Validator(json.loads((SCHEMA_DIR / schema).read_text())).validate(document)


def test_version_matches_the_release() -> None:
    assert PLUGIN["version"] == __version__


def test_manifest_describes_this_package() -> None:
    assert PLUGIN["$schema"] == f"{SCHEMAS}/plugin.schema.json"
    assert PLUGIN["name"] == PROJECT["name"]
    assert PLUGIN["license"] == PROJECT["license"]
    assert PLUGIN["repository"] == PROJECT["urls"]["Repository"]
    assert all(word == word.lower() and " " not in word for word in PLUGIN["keywords"])


def test_mcp_server_runs_from_pypi_on_a_supported_python() -> None:
    assert MCP["$schema"] == f"{SCHEMAS}/mcp.schema.json"
    server = MCP["mcpServers"]["web-router"]
    script = server["args"][-1]
    assert PROJECT["scripts"][script] == "web_router.mcp_cli:main"
    assert [server["type"], server["command"], *server["args"]] == [
        "stdio",
        "uvx",
        "--python",
        PROJECT["requires-python"],
        "--from",
        f"{PROJECT['name']}[mcp]",
        script,
    ]


def test_bundled_skill_is_at_the_plugin_root() -> None:
    """Agent Plugins finds skills under ``skills/`` next to ``plugin.json``."""
    assert (ROOT / "skills" / "web-router" / "SKILL.md").is_file()
