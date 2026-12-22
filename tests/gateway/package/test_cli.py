"""``webrouter-gateway``: help, version, and export-config, which never prints a resolved secret."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from tests.gateway.package.conftest import EXAMPLE, WriteConfig
from web_router_gateway import __version__
from web_router_gateway.cli import main


def test_help_lists_the_commands(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as caught:
        main(["--help"])
    assert caught.value.code == 0
    assert "export-config" in capsys.readouterr().out


def test_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        main(["--version"])
    assert capsys.readouterr().out.strip() == f"webrouter-gateway {__version__}"


def test_a_command_is_required(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as caught:
        main([])
    assert caught.value.code == 2
    assert "COMMAND" in capsys.readouterr().err


def test_export_config_prints_references_not_secrets(
    write_config: WriteConfig, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("TAVILY_API_KEY", "tvly-MUST-NOT-APPEAR")
    monkeypatch.setenv("WEB_ROUTER_GATEWAY_DATABASE_URL", "postgresql://gw:MUST-NOT-APPEAR@db/gw")
    assert main(["--config", str(write_config(EXAMPLE)), "export-config"]) == 0
    out = capsys.readouterr().out
    assert "MUST-NOT-APPEAR" not in out
    exported = yaml.safe_load(out)
    assert exported["credentials"][0]["values"] == {"api_key": "env:TAVILY_API_KEY"}
    assert exported["database"]["url"] == "env:WEB_ROUTER_GATEWAY_DATABASE_URL"


def test_export_config_output_loads_back(
    write_config: WriteConfig, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    assert main(["--config", str(write_config(EXAMPLE)), "export-config"]) == 0
    first = capsys.readouterr().out
    again = tmp_path / "exported.yaml"
    again.write_text(first, encoding="utf-8")
    assert main(["--config", str(again), "export-config"]) == 0
    assert capsys.readouterr().out == first


def test_export_config_help_says_where_the_stored_time_zone_is(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        main(["--help"])
    assert "`webrouter-gateway admin timezone` prints the time zone in use" in " ".join(capsys.readouterr().out.split())


def test_a_bad_config_exits_2_with_the_reason(write_config: WriteConfig, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--config", str(write_config("keyless: perhaps\n")), "export-config"]) == 2
    assert "keyless" in capsys.readouterr().err
