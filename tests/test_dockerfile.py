"""The images' base layers are pinned by digest, so a rebuild cannot pick up a moved tag."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
DOCKERFILE = ROOT / "Dockerfile"
GATEWAY_DIR = ROOT / "packages" / "webrouter-gateway"
GATEWAY_DOCKERFILE = GATEWAY_DIR / "Dockerfile"


@pytest.mark.parametrize("dockerfile", [DOCKERFILE, GATEWAY_DOCKERFILE], ids=["mcp", "gateway"])
def test_every_base_image_is_pinned_by_digest(dockerfile: Path) -> None:
    text = dockerfile.read_text()
    images = re.findall(r"^ARG \w+_IMAGE=(\S+)$", text, flags=re.MULTILINE)
    froms = re.findall(r"^FROM (\S+)(?: AS (\w+))?", text, flags=re.MULTILINE)

    assert images, "the base images are named in ARG ..._IMAGE lines"
    assert all(re.search(r"@sha256:[0-9a-f]{64}$", image) for image in images)
    stages: set[str] = set()
    for image, stage in froms:
        assert image.startswith("${") or image in stages, "every FROM uses a pinned ARG or an earlier stage"
        if stage:
            stages.add(stage)
    assert "COPY --from=" not in text.replace("COPY --from=uv ", "").replace("COPY --from=build ", "")


def test_the_gateway_image_runs_unprivileged() -> None:
    text = GATEWAY_DOCKERFILE.read_text()
    user = re.findall(r"^USER (\S+)$", text, flags=re.MULTILINE)
    assert user == ["webrouter"]
    assert text.index("USER webrouter") < text.index("ENTRYPOINT")
    assert not re.search(r"playwright|chromium", text, flags=re.IGNORECASE)
    assert re.search(r'^ENTRYPOINT \["webrouter-gateway"\]$', text, flags=re.MULTILINE)


def test_the_gateway_build_context_holds_no_secret() -> None:
    ignore = [line for line in (GATEWAY_DIR / "Dockerfile.dockerignore").read_text().splitlines() if line]
    assert next(line for line in ignore if not line.startswith("#")) == "*", "everything is excluded first"
    assert not any(line.startswith("!deploy") for line in ignore)
    assert {"**/.env", "**/.env.*", "**/*.env"} <= set(ignore)
