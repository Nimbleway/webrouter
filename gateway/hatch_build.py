"""Ship ``src/web_router_gateway`` and the license files, which live outside this folder.

In a checkout they sit one level up, beside the library. The sdist copies them in, so a wheel
built from the sdist finds them at its own root instead.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from hatchling.builders.hooks.plugin.interface import BuildHookInterface

PACKAGE = Path("src", "web_router_gateway")
LICENSES = ("LICENSE", "NOTICE")


def _find(root: Path, relative: Path) -> Path:
    for base in (root, root.parent):
        if (base / relative).exists():
            return base / relative
    raise FileNotFoundError(f"{relative} is neither in {root} nor in {root.parent}")


class GatewayBuildHook(BuildHookInterface):
    def initialize(self, version: str, build_data: dict[str, Any]) -> None:
        if version == "editable":
            return  # dev-mode-dirs puts ../src on the path instead
        root = Path(self.root)
        package = _find(root, PACKAGE)
        wheel = self.target_name == "wheel"
        build_data["force_include"][str(package)] = "web_router_gateway" if wheel else PACKAGE.as_posix()
        for name in LICENSES:
            path = _find(root, Path(name))
            if wheel:
                build_data["extra_metadata"][str(path)] = f"licenses/{name}"
            else:
                build_data["force_include"][str(path)] = name
