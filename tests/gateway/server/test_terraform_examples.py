"""The Terraform examples agree with the Gateway they run. `tofu test`, run by hand, checks the HCL itself."""

from __future__ import annotations

import re
from pathlib import Path
from textwrap import dedent

import pytest

from web_router_gateway.config import load_config
from web_router_gateway.constants import ENV_CONFIG, ENV_FIELDS, ENV_PREFIX, ENV_SECRETS
from web_router_gateway.middleware.client_ip import ClientIpResolver
from web_router_gateway.observability.constants import HEALTH_PATH, READY_PATH
from web_router_gateway.periodic import STOP_SECONDS
from web_router_gateway.server.bind import check_binds
from web_router_gateway.server.constants import CUT_OFF_SETTLE_SECONDS, GRACEFUL_SHUTDOWN_SECONDS, KEEP_ALIVE_SECONDS
from web_router_gateway.storage.url import database_url

EXAMPLES_DIR = Path(__file__).resolve().parents[3] / "deploy" / "terraform" / "examples"
AWS_DIR = EXAMPLES_DIR / "aws-ecs"
AWS_SERVICE = (AWS_DIR / "service.tf").read_text()
AWS_NETWORK = (AWS_DIR / "network.tf").read_text()
AWS_DATABASE = (AWS_DIR / "database.tf").read_text()
GOOGLE_DIR = EXAMPLES_DIR / "google-cloud-run"
GOOGLE_SERVICE = (GOOGLE_DIR / "service.tf").read_text()
GOOGLE_DATABASE = (GOOGLE_DIR / "database.tf").read_text()


def _only(pattern: str, text: str) -> str:
    (value,) = re.findall(pattern, text)
    return str(value)


def _task_env() -> dict[str, str]:
    """What the .tf files set on the task, with sample values for the ones AWS fills in."""
    return {
        f"{ENV_PREFIX}CLIENT_IP_MODE": _only(rf'"{ENV_PREFIX}CLIENT_IP_MODE", value = "(\w+)"', AWS_SERVICE),
        f"{ENV_PREFIX}TRUSTED_PROXIES": "10.0.0.0/24,10.0.1.0/24",
        f"{ENV_PREFIX}DATABASE_URL": _only(r'format\("(postgresql://[^"]+)"', AWS_DATABASE) % ("x", "db.example:5432"),
    }


def test_the_configuration_starts_with_the_tasks_environment() -> None:
    assert 'join(",", [for subnet in data.aws_subnet.public : subnet.cidr_block])' in AWS_SERVICE
    environ = _task_env()
    config = load_config(AWS_DIR / "gateway.yaml", environ=environ).config
    check_binds(config)
    assert config.server.data.host == "0.0.0.0"  # the load balancer reaches the task from outside its loopback
    # Behind the load balancer, a caller is the address it adds to the header, not the load balancer's own.
    caller = ClientIpResolver(config.server.client_ip).resolve("10.0.1.7", [(b"x-forwarded-for", b"203.0.113.7")])
    assert str(caller.address) == "203.0.113.7"
    url = database_url(config, environ)
    assert url.username == _only(r'username\s+= "(\w+)"', AWS_DATABASE)
    assert url.database == _only(r'db_name\s+= "(\w+)"', AWS_DATABASE)
    assert url.query == {"sslmode": "verify-full"}
    longest_call = config.timeouts.call_seconds + config.limits.wait_seconds
    assert longest_call < int(_only(r"longest_call_seconds\s+= (\d+)", AWS_NETWORK)) < KEEP_ALIVE_SECONDS
    assert re.search(r"idle_timeout\s+= local\.longest_call_seconds\n", AWS_NETWORK)


def test_the_load_balancer_reaches_the_gateway() -> None:
    data = load_config(AWS_DIR / "gateway.yaml", environ=_task_env()).config.server.data
    port = str(data.port)
    # In the file's order: into and out of the load balancer, then into the Gateway, into PostgreSQL and out.
    rules = [("443", "443"), (port, port), (port, port), ("5432", "5432"), ("0", "0")]
    assert re.findall(r"from_port\s+= (\d+)\s+to_port\s+= (\d+)", AWS_NETWORK) == rules
    target_group_and_listener = re.findall(r"^  port\s+= (\d+)", AWS_NETWORK, re.MULTILINE)
    assert target_group_and_listener == [port, "443"]
    assert re.findall(r"(?:containerPort|container_port)\s+= (\d+)", AWS_SERVICE) == [port, port]
    assert _only(r'\bpath\s+= "([^"]+)"', AWS_NETWORK) == READY_PATH


def test_the_task_migrates_then_starts_with_its_secrets() -> None:
    assert re.findall(r'command\s+= \["(\w+)"\]', AWS_SERVICE) == ["migrate", "up"]
    assert re.findall(r"for name, arn in local\.(\w+)", AWS_SERVICE) == ["database_url", "secrets"]


@pytest.mark.parametrize(
    ("service", "names"),
    [
        (AWS_SERVICE, {"CLIENT_IP_MODE", "TRUSTED_PROXIES", "DATABASE_URL", "MASTER_KEY"}),
        (GOOGLE_SERVICE, {"CONFIG", "DATABASE_URL", "MASTER_KEY"}),
    ],
    ids=["aws-ecs", "google-cloud-run"],
)
def test_the_example_sets_only_variables_the_gateway_reads(service: str, names: set[str]) -> None:
    found = set(re.findall(rf"{ENV_PREFIX}[A-Z_]+", service))
    assert found == {f"{ENV_PREFIX}{name}" for name in names}
    assert found <= {ENV_CONFIG, *ENV_FIELDS, *ENV_SECRETS}


def test_ecs_waits_for_the_gateway_to_stop() -> None:
    longest_stop = GRACEFUL_SHUTDOWN_SECONDS + max(CUT_OFF_SETTLE_SECONDS, STOP_SECONDS)
    assert int(_only(r"stopTimeout\s+= (\d+)", AWS_SERVICE)) > longest_stop


def test_the_image_build_gets_only_what_the_dockerfile_copies() -> None:
    copied = re.findall(r"^COPY (?:--\S+ )*(\S+) \S+$", (AWS_DIR / "Dockerfile").read_text(), re.MULTILINE)
    lines = (AWS_DIR / ".dockerignore").read_text().splitlines()
    assert copied
    assert [line for line in lines if not line.startswith("#")] == ["*", *(f"!{name}" for name in copied)]


def test_the_image_leaves_the_configuration_open_to_the_gateway() -> None:
    dockerfile = (AWS_DIR / "Dockerfile").read_text()
    (path,) = re.findall(rf"{ENV_CONFIG}=(\S+)", dockerfile)
    # COPY gives a folder it makes the file's mode, which would shut the Gateway's user out: make the folder first.
    before, _, _ = dockerfile.partition(f"\nCOPY --chmod=0644 gateway.yaml {path}\n")
    assert before != dockerfile
    assert f"&& mkdir {Path(path).parent}\n" in before


def test_the_configuration_starts_with_the_cloud_run_environment() -> None:
    template = _only(r'format\("(postgresql://[^"]+)"', GOOGLE_DATABASE)
    environ = {f"{ENV_PREFIX}DATABASE_URL": template % ("x", "project:region:name")}
    config = load_config(GOOGLE_DIR / "gateway.yaml", environ=environ).config
    check_binds(config)
    url = database_url(config, environ)
    assert _only(r'name\s+= "cloudsql"\s+mount_path = "([^"]+)"', GOOGLE_SERVICE) == "/cloudsql"
    assert url.query == {"unix_sock": "/cloudsql/project:region:name/.s.PGSQL.5432"}
    assert url.username == _only(r'"google_sql_user" "this" {\s+name\s+= "([^"]+)"', GOOGLE_DATABASE)
    assert url.database == _only(r'"google_sql_database" "this" {\s+name\s+= "([^"]+)"', GOOGLE_DATABASE)
    longest_call = config.timeouts.call_seconds + config.limits.wait_seconds
    assert int(_only(r'timeout\s+= "(\d+)s"', GOOGLE_SERVICE)) >= longest_call + 10
    assert config.server.data.host == "0.0.0.0"  # Cloud Run reaches the instance from outside its loopback
    assert f"container_port = {config.server.data.port}\n" in GOOGLE_SERVICE
    # No caller can choose its own address: Cloud Run's peer address is not trusted, whatever the header says.
    resolver = ClientIpResolver(config.server.client_ip)
    assert resolver.resolve("169.254.1.1", [(b"x-forwarded-for", b"203.0.113.7")]).address is None


def test_cloud_run_starts_the_gateway_and_probes_it() -> None:
    command = 'command = ["sh", "-c", "webrouter-gateway migrate && exec webrouter-gateway up"]\n'
    assert command in GOOGLE_SERVICE
    assert not re.search(r"\bport\s+=", GOOGLE_SERVICE)  # a probe with no port of its own uses the container's
    for probe, path in (("startup_probe", READY_PATH), ("liveness_probe", HEALTH_PATH)):
        assert _only(rf'{probe} {{[^"]*path = "([^"]+)"', GOOGLE_SERVICE) == path
    folder = _only(r'name\s+= "config"\s+mount_path = "([^"]+)"', GOOGLE_SERVICE)
    file = _only(r'items {\s+path\s+= "([^"]+)"', GOOGLE_SERVICE)
    assert _only(rf'"{ENV_CONFIG}"\s+value = "([^"]+)"', GOOGLE_SERVICE) == f"{folder}/{file}"
    assert f'secret_data = file("${{path.module}}/{file}")\n' in GOOGLE_SERVICE
    assert "version = google_secret_manager_secret_version.config.version " in GOOGLE_SERVICE  # an edit takes effect
    mounted, volumes = (
        re.findall(rf'{block} {{\s+name\s+= "(\w+)"', GOOGLE_SERVICE) for block in ("volume_mounts", "volumes")
    )
    assert mounted == volumes == ["config", "cloudsql"]
    # The socket's folder is named after the instance's connection name.
    assert "instances = [google_sql_database_instance.this.connection_name]\n" in GOOGLE_SERVICE
    assert "secret_data, google_sql_database_instance.this.connection_name)\n" in GOOGLE_DATABASE


def test_callers_reach_cloud_run_and_it_reaches_its_secrets_and_database() -> None:
    assert re.search(r"invoker_iam_disabled\s+= true\b", GOOGLE_SERVICE)
    assert "ingress" not in GOOGLE_SERVICE  # Cloud Run's default takes calls from the internet
    assert "service_account = google_service_account.this.email\n" in GOOGLE_SERVICE
    roles = re.findall(r'role\s+= "roles/([^"]+)"\s+member\s+= google_service_account\.this\.member\n', GOOGLE_SERVICE)
    assert roles == ["cloudsql.client", "secretmanager.secretAccessor"]


@pytest.mark.parametrize("folder", [AWS_DIR, GOOGLE_DIR], ids=lambda folder: folder.name)
def test_the_readme_sets_the_vendor_variables_the_configuration_reads(folder: Path) -> None:
    read = re.findall(r"env:([A-Z_]+)", (folder / "gateway.yaml").read_text())
    assert read
    assert read == re.findall(r"^ +vendor_\w+ += { (\w+) =", (folder / "README.md").read_text(), re.MULTILINE)


@pytest.mark.parametrize("folder", [AWS_DIR, GOOGLE_DIR], ids=lambda folder: folder.name)
def test_the_readme_s_key_change_adds_the_old_key_to_the_configuration(folder: Path, tmp_path: Path) -> None:
    lines = dedent(_only(r"(?s)```yaml\n(.*?) *```", (folder / "README.md").read_text()))
    (tmp_path / "gateway.yaml").write_text((folder / "gateway.yaml").read_text() + lines)
    secrets = load_config(tmp_path / "gateway.yaml", environ={}).config.secrets
    assert secrets.previous_master_key == "env:OLD_MASTER_KEY"
