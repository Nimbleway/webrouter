"""The images' base layers are pinned by digest, so a rebuild cannot pick up a moved tag."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
DOCKERFILE = ROOT / "Dockerfile"
GATEWAY_DIR = ROOT / "packages" / "webrouter-gateway"
GATEWAY_DOCKERFILE = GATEWAY_DIR / "Dockerfile"
WORKER_DIR = GATEWAY_DIR / "browser-worker"
WORKER_DOCKERFILE = WORKER_DIR / "Dockerfile"

# Linux's namespace flags: what Chromium's sandbox needs, and the rest (mount, cgroup, UTS, IPC).
CLONE_USER, CLONE_PID, CLONE_NET = 0x10000000, 0x20000000, 0x40000000
CLONE_OTHER_NAMESPACES = 0x00020000 | 0x02000000 | 0x04000000 | 0x08000000


@pytest.mark.parametrize(
    "dockerfile", [DOCKERFILE, GATEWAY_DOCKERFILE, WORKER_DOCKERFILE], ids=["mcp", "gateway", "worker"]
)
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


def test_the_worker_image_is_the_gateways_bases_and_runs_unprivileged_with_the_sandbox_on() -> None:
    text = WORKER_DOCKERFILE.read_text()
    bases = [
        re.findall(r"^ARG \w+_IMAGE=.*$", path.read_text(), flags=re.M)
        for path in (WORKER_DOCKERFILE, GATEWAY_DOCKERFILE)
    ]
    assert bases[0] == bases[1]
    assert re.findall(r"^USER (\S+)$", text, flags=re.MULTILINE) == ["webrouter"]
    assert "no-sandbox" not in text
    assert 'ENTRYPOINT ["tini", "--", "python",' in text, "Python as the first process ignores an early stop"


def test_the_worker_profile_refuses_what_it_does_not_name() -> None:
    profile = json.loads((WORKER_DIR / "seccomp.json").read_text())
    allowed = {
        name: rule.get("args") for rule in profile["syscalls"] for name in rule["names"] if "ALLOW" in rule["action"]
    }

    assert profile["defaultAction"] == "SCMP_ACT_ERRNO"
    refused = {"add_key", "bpf", "clone3", "init_module", "io_uring_setup", "keyctl", "mount", "perf_event_open"}
    assert not (refused | {"ptrace", "setns", "syslog", "userfaultfd"}) & set(allowed)
    sockets = [
        [(arg["index"], arg["value"], arg.get("valueTwo"), arg["op"]) for arg in rule["args"]]
        for rule in profile["syscalls"]
        if {"socket", "socketpair"} & set(rule["names"])
    ]
    unix, ipv4, ipv6, netlink = ((0, family, None, "SCMP_CMP_EQ") for family in (1, 2, 10, 16))
    stream, datagram = ((1, 15, kind, "SCMP_CMP_MASKED_EQ") for kind in (1, 2))  # the bits above are only flags
    assert sockets == [
        [unix],
        [ipv4, stream],
        [ipv4, datagram],
        [ipv6, stream],
        [ipv6, datagram],
        [netlink, (2, 0, None, "SCMP_CMP_EQ")],
    ], "raw sockets, and netlink's other protocols, are not for a page"
    assert [arg["value"] for arg in allowed["socketpair"]] == [1], "asyncio needs a pair of unix sockets"
    for name, kept in (("clone", CLONE_USER | CLONE_PID | CLONE_NET), ("unshare", CLONE_USER | CLONE_PID | CLONE_NET)):
        [rule] = allowed[name]
        assert (rule["op"], rule["valueTwo"], rule["value"] & kept) == ("SCMP_CMP_MASKED_EQ", 0, 0)
        assert rule["value"] & CLONE_OTHER_NAMESPACES == CLONE_OTHER_NAMESPACES


@pytest.mark.parametrize("folder", [GATEWAY_DIR, WORKER_DIR], ids=["gateway", "worker"])
def test_the_gateway_build_context_holds_no_secret(folder: Path) -> None:
    ignore = [line for line in (folder / "Dockerfile.dockerignore").read_text().splitlines() if line]
    assert next(line for line in ignore if not line.startswith("#")) == "*", "everything is excluded first"
    assert not any(line.startswith("!deploy") for line in ignore)
    assert {"**/.env", "**/.env.*", "**/*.env"} <= set(ignore)
