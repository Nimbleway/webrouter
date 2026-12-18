"""Judge a standalone run: the rules that always hold, then what changed against the committed baseline.

``invariants`` fails a run that shows the Gateway, a server dependency, a network connection or saved state.
``against_baseline`` fails what would break a caller -- a public name, parameter, error, tool, entry point or
extra gone, a new base dependency -- and notes additions, which need no baseline refresh to pass.
"""

from __future__ import annotations

import os
from typing import Any

from tests.standalone.probes._shared import FORBIDDEN_DISTRIBUTIONS

GATEWAY_PACKAGE = "web_router_gateway"
EXPECTED_SEARCH = ["standalone", ["https://example.com/"]]


def _forbidden_requirements(wheel: dict[str, Any]) -> list[str]:
    declared = {*wheel["requires"], *(name for names in wheel["extras"].values() for name in names)}
    return sorted(declared & FORBIDDEN_DISTRIBUTIONS)


def _environment(label: str, env: dict[str, Any], venv: str) -> list[str]:
    problems = [f"{label}: Gateway or server distribution installed: {name}" for name in env["forbidden_distributions"]]
    if env["gateway_importable"]:
        problems.append(f"{label}: {GATEWAY_PACKAGE} is importable")
    if not env["net_guard"]:
        problems.append(f"{label}: the network guard is not loaded")
    if not env["web_router_file"].startswith(venv + os.sep):
        problems.append(f"{label}: web_router imported from {env['web_router_file']}, not the clean venv")
    return problems


def _calls(direct: dict[str, Any]) -> list[str]:
    problems = []
    for mode in ("sync", "async"):
        if direct[mode]["search"] != EXPECTED_SEARCH or direct[mode]["fallback"] != "standalone":
            problems.append(f"{mode} direct calls answered {direct[mode]}")
    problems += [f"direct calls loaded {module}" for module in direct["forbidden_modules"]]
    problems += [f"no keyless {method} chain" for method, chain in direct["keyless"].items() if not chain]
    return problems


def invariants(observed: dict[str, Any]) -> list[str]:
    """Failures no baseline can excuse."""
    problems = [f"wheel declares {name}" for name in _forbidden_requirements(observed["wheel"])]
    if GATEWAY_PACKAGE in observed["wheel"]["packages"]:
        problems.append(f"wheel ships {GATEWAY_PACKAGE}")
    problems += _environment("base venv", observed["direct"]["environment"], observed["venvs"]["base"])
    problems += _environment("mcp venv", observed["mcp"]["environment"], observed["venvs"]["mcp"])
    problems += _calls(observed["direct"])
    problems += [f"network attempt: {line}" for line in observed["network"]]
    problems += [f"state written under HOME or the work directory: {path}" for path in observed["state"]]
    problems += [f"CLI {name} failed: {result}" for name, result in observed["cli"].items() if not result["ok"]]
    if observed["mcp"]["mcp"]["budget_status_error"]:
        problems.append("MCP budget_status returned an error")
    if observed["mcp"]["mcp"]["keyless"] != observed["direct"]["keyless"]:
        problems.append(f"MCP capabilities list other keyless chains: {observed['mcp']['mcp']['keyless']}")
    return problems


def project(observed: dict[str, Any]) -> dict[str, Any]:
    """The part of a run the baseline keeps."""
    return {
        "requires": observed["wheel"]["requires"],
        "extras": observed["wheel"]["extras"],
        "entry_points": observed["wheel"]["entry_points"],
        "errors": {"direct": observed["direct"]["sync"]["failure"], "cli": observed["cli"]["refused"]["error"]},
        "framework_imports": observed["direct"]["framework_imports"],
        "mcp_tools": observed["mcp"]["mcp"]["tools"],
        "api": observed["api"],
    }


def _sets(label: str, old: list[str], new: list[str], *, added_fails: bool = False) -> tuple[list[str], list[str]]:
    removed = [f"{label}: {item} removed" for item in sorted(set(old) - set(new))]
    added = [f"{label}: {item} added" for item in sorted(set(new) - set(old))]
    return (removed + added, []) if added_fails else (removed, added)


def _mapping(
    label: str, old: dict[str, list[str]], new: dict[str, list[str]], *, lost_fails: bool = True
) -> tuple[list[str], list[str]]:
    """A key gone fails; a member gone fails when ``lost_fails``, and is otherwise noted with the additions."""
    failures, notes = _sets(label, list(old), list(new))
    for key in sorted(old.keys() & new.keys()):
        lost, gained = _sets(f"{label} {key}", old[key], new[key])
        (failures if lost_fails else notes).extend(lost)
        notes += gained
    return failures, notes


def against_baseline(baseline: dict[str, Any], observed: dict[str, Any]) -> tuple[list[str], list[str]]:
    """``(failures, notes)`` for this run against ``baseline``."""
    current = project(observed)
    results = [
        _sets("base dependency", baseline["requires"], current["requires"], added_fails=True),
        _mapping("extra", baseline["extras"], current["extras"], lost_fails=False),
        _sets("entry point", baseline["entry_points"], current["entry_points"]),
        _sets("MCP tool", baseline["mcp_tools"], current["mcp_tools"]),
        _mapping("public API", baseline["api"], current["api"]),
    ]
    failures = [failure for found, _ in results for failure in found]
    notes = [note for _, noted in results for note in noted]
    for key in ("errors", "framework_imports"):
        if baseline[key] != current[key]:
            failures.append(f"{key} changed: {baseline[key]} -> {current[key]}")
    return failures, notes
