"""The reuse boundary: the library never imports the gateway, and the gateway uses only public library names."""

from __future__ import annotations

import ast
from collections.abc import Iterator
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
SRC = {"web_router": ROOT / "src", "web_router_gateway": ROOT / "packages" / "webrouter-gateway" / "src"}


def _imports(package: str) -> Iterator[tuple[Path, str, tuple[str, ...]]]:
    """Yield (file, module, imported names) for every import statement in a package."""
    for path in sorted((SRC[package] / package).rglob("*.py")):
        for module, names in _file_imports(path):
            yield path, module, names


def _file_imports(path: Path) -> Iterator[tuple[str, tuple[str, ...]]]:
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            yield from ((alias.name, ()) for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            yield node.module, tuple(alias.name for alias in node.names)


def _private_use(module: str, names: tuple[str, ...]) -> bool:
    parts = module.split(".")
    if parts[0] != "web_router":
        return False
    return any(part.startswith("_") for part in parts[1:]) or any(name.startswith("_") for name in names)


def test_the_library_never_imports_the_gateway() -> None:
    offenders = [
        f"{path}: {module}" for path, module, _ in _imports("web_router") if module.startswith("web_router_gateway")
    ]
    assert offenders == []


def test_the_gateway_uses_no_private_library_name() -> None:
    offenders = [
        f"{path}: {module}" for path, module, names in _imports("web_router_gateway") if _private_use(module, names)
    ]
    assert offenders == []


@pytest.mark.parametrize(
    ("module", "names", "private"),
    [
        ("web_router._http", (), True),
        ("web_router.providers._base", ("X",), True),
        ("web_router", ("_resolve",), True),
        ("web_router", ("WebRouter",), False),
        ("web_router_gateway._version", ("__version__",), False),
        ("yaml", ("_private",), False),
    ],
)
def test_the_private_name_check(module: str, names: tuple[str, ...], private: bool) -> None:
    assert _private_use(module, names) is private
