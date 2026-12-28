"""The browser overlay keeps workers apart without Docker: deploy/compose/browser-check.sh tries the ways out live."""

from __future__ import annotations

import re
import runpy
import shutil
import ssl
import subprocess
from ipaddress import ip_address, ip_network
from pathlib import Path
from typing import Any

import pytest
import yaml

from web_router_gateway.constants import ENV_PREFIX

COMPOSE_DIR = Path(__file__).resolve().parents[3] / "deploy" / "compose"
WORKERS = ("browser-worker-1", "browser-worker-2")


@pytest.fixture(scope="module")
def overlay() -> dict[str, Any]:
    document: dict[str, Any] = yaml.safe_load((COMPOSE_DIR / "compose.browser.yaml").read_text())
    return document


def test_each_worker_is_alone_on_a_network_the_host_is_not_on(overlay: dict[str, Any]) -> None:
    services = overlay["services"]
    own = [services[name]["networks"] for name in WORKERS]
    assert own == [["browser-1"], ["browser-2"]]
    for (network,) in own:
        members = {name for name, service in services.items() if network in service.get("networks", ())}
        assert members & set(WORKERS) == {WORKERS[own.index([network])]}
        assert members - set(WORKERS) == {"browser-egress", "gateway"}
        assert overlay["networks"][network] == {"driver": "macvlan", "internal": True, "enable_ipv6": False}
    for neighbour in ("browser-egress", "gateway"):
        assert services[neighbour]["sysctls"] == {
            "net.ipv4.conf.all.arp_ignore": 1,
            "net.ipv4.conf.all.accept_source_route": 0,
        }


def test_the_proxy_joins_no_network_of_the_base_stack(overlay: dict[str, Any]) -> None:
    proxy = overlay["services"]["browser-egress"]
    assert proxy["networks"] == ["browser-1", "browser-2", "browser-out"]
    assert overlay["networks"]["browser-out"] == {"enable_ipv6": False}
    assert re.search(r"@sha256:[0-9a-f]{64}$", proxy["image"])
    assert not any("allow" in flag for flag in proxy["command"])
    assert any(flag.startswith("--deny-range=${WEB_ROUTER_BROWSER_HOST_ADDRESS:?") for flag in proxy["command"])


def test_the_proxy_refuses_each_address_the_live_check_tries(overlay: dict[str, Any]) -> None:
    probe = runpy.run_path(str(COMPOSE_DIR / "browser-check" / "probe.py"))
    flags = [flag for flag in overlay["services"]["browser-egress"]["command"] if flag.startswith("--deny-range=")]
    ranges = [ip_network(re.sub(r"\$\{.*\}", "1.0.0.1", flag.removeprefix("--deny-range="))) for flag in flags]
    for target in (target for target, rule in probe["DENIED"].items() if rule == probe["CONFIGURED"]):
        address = ip_address(target.rpartition(":")[0].strip("[]"))
        assert any(address in network for network in ranges), target


def test_a_page_can_exhaust_neither_the_host_nor_its_privileges(overlay: dict[str, Any]) -> None:
    for name in (*WORKERS, "browser-egress"):
        service = overlay["services"][name]
        assert service["read_only"] is True
        assert service["cap_drop"] == ["ALL"]
        assert "no-new-privileges:true" in service["security_opt"]
        assert service["logging"]["options"] == {"max-size": "10m", "max-file": "3"}
        assert service["mem_limit"] == service["memswap_limit"]
        assert service["pids_limit"] > 0
    for name in WORKERS:
        worker = overlay["services"][name]
        assert worker["restart"] == "always"  # each session gets a new, empty container start
        (seccomp,) = (option for option in worker["security_opt"] if option.startswith("seccomp="))
        assert (COMPOSE_DIR / seccomp.removeprefix("seccomp=")).is_file()


def test_a_worker_is_healthy_only_while_it_reaches_the_proxy(overlay: dict[str, Any]) -> None:
    for name in WORKERS:
        probe = overlay["services"][name]["healthcheck"]["test"][-1]
        assert "('127.0.0.1', 9443), ('browser-egress', 4750)" in probe


def test_one_worker_builds_the_image_they_share(overlay: dict[str, Any]) -> None:
    first, second = (overlay["services"][name] for name in WORKERS)
    assert first["image"] == second["image"]
    assert "build" in first
    assert "build" not in second
    assert second["pull_policy"] == "never"


def test_a_worker_gets_its_certificates_and_no_other_secret(overlay: dict[str, Any]) -> None:
    for name in WORKERS:
        worker = overlay["services"][name]
        assert worker["volumes"] == [f"./secrets/{name}:/run/webrouter-tls:ro"]
        assert worker["environment"] == {"WEB_ROUTER_BROWSER_PROXY": "http://browser-egress:4750"}
        assert not {"env_file", "secrets", "ports"} & worker.keys()


def test_the_overlay_repeats_the_host_of_gateway_yaml(overlay: dict[str, Any]) -> None:
    # The Gateway refuses to start when this variable and gateway.yaml disagree.
    host = yaml.safe_load((COMPOSE_DIR / "gateway.yaml").read_text())["server"]["data"]["host"]
    assert overlay["services"]["gateway"]["environment"] == {f"{ENV_PREFIX}HOST": host}


def test_the_check_never_takes_its_project_or_images_from_the_caller() -> None:
    script = (COMPOSE_DIR / "browser-check.sh").read_text()
    files = [COMPOSE_DIR / name for name in ("compose.yaml", "compose.browser.yaml", "browser-check/compose.yaml")]
    variables = {name for file in files for name in re.findall(r"\$\{(\w+)", file.read_text())}
    for name in {"COMPOSE_PROJECT_NAME", "COMPOSE_FILE"} | variables - {f"{ENV_PREFIX}MASTER_KEY"}:
        assert re.search(rf"^export {name}=[^$\s]+$", script, re.MULTILINE), f"browser-check.sh must pin {name}"


def _context(folder: Path, purpose: ssl.Purpose) -> ssl.SSLContext:
    context = ssl.create_default_context(purpose, cafile=str(folder / "ca.crt"))
    context.verify_flags |= ssl.VERIFY_X509_STRICT
    context.verify_mode = ssl.CERT_REQUIRED
    context.load_cert_chain(folder / "tls.crt", folder / "tls.key")
    return context


def _handshake(client: Path, server: Path, host: str) -> None:
    to_client, to_server = ssl.MemoryBIO(), ssl.MemoryBIO()
    ends = (
        _context(client, ssl.Purpose.SERVER_AUTH).wrap_bio(to_client, to_server, server_hostname=host),
        _context(server, ssl.Purpose.CLIENT_AUTH).wrap_bio(to_server, to_client, server_side=True),
    )
    for end in ends * 2:
        try:
            end.do_handshake()
        except ssl.SSLWantReadError:
            continue


@pytest.mark.skipif(shutil.which("openssl") is None, reason="init-browser-certs.sh needs openssl")
def test_only_the_gateway_can_command_a_worker(tmp_path: Path) -> None:
    script = shutil.copy(COMPOSE_DIR / "init-browser-certs.sh", tmp_path)
    subprocess.run(["bash", script], check=True, capture_output=True)
    secrets = tmp_path / "secrets"
    gateway, first, second = (secrets / name for name in ("gateway", *WORKERS))
    _handshake(gateway, first, host=first.name)
    with pytest.raises(ssl.SSLError, match="unsuitable certificate purpose"):
        _handshake(second, first, host=first.name)
    with pytest.raises(ssl.SSLError, match="Hostname mismatch"):
        _handshake(gateway, second, host=first.name)
    with pytest.raises(ssl.SSLError, match="unsuitable certificate purpose"):
        _handshake(gateway, gateway, host=gateway.name)

    before = (first / "tls.crt").read_text()
    subprocess.run(["bash", script, "browser-worker-3"], check=True, capture_output=True)
    assert (first / "tls.crt").read_text() == before
    _handshake(gateway, secrets / "browser-worker-3", host="browser-worker-3")
    assert secrets.stat().st_mode & 0o777 == 0o700
    # The containers' user is not the one that ran the script.
    assert {file.stat().st_mode & 0o777 for file in first.iterdir()} == {0o644}
    assert not any((folder / "browser-ca.key").exists() for folder in (gateway, first, second))

    (secrets / "browser-ca.crt").unlink()
    refused = subprocess.run(["bash", script, "browser-worker-4"], check=False, capture_output=True, text=True)
    assert refused.returncode == 1
    assert "browser-ca.crt is missing" in refused.stderr
    assert (first / "tls.crt").read_text() == before
