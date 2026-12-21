"""Secret references resolve at use, from a variable or a file, and an error names the source, not the secret."""

from __future__ import annotations

from pathlib import Path

import pytest

from web_router_gateway.config import resolve
from web_router_gateway.errors import GatewayConfigError


def test_an_env_reference_reads_the_variable() -> None:
    secret = resolve("env:TAVILY_API_KEY", {"TAVILY_API_KEY": "tvly-abc"})
    assert secret.get_secret_value() == "tvly-abc"
    assert "tvly-abc" not in repr(secret)


@pytest.mark.parametrize("environ", [{}, {"TAVILY_API_KEY": ""}, {"TAVILY_API_KEY": " \n"}])
def test_an_unset_variable_is_an_error_naming_it(environ: dict[str, str]) -> None:
    with pytest.raises(GatewayConfigError, match="TAVILY_API_KEY is not set"):
        resolve("env:TAVILY_API_KEY", environ)


def test_a_file_reference_reads_the_file_without_its_final_newline(tmp_path: Path) -> None:
    path = tmp_path / "master"
    path.write_text("key-from-file\n", encoding="utf-8")
    assert resolve(f"file:{path}").get_secret_value() == "key-from-file"


@pytest.mark.parametrize(("content", "expected"), [(b"key\r\n", "key"), (b"\xef\xbb\xbfkey\n", "key")])
def test_a_file_reference_drops_one_line_ending_and_a_bom(tmp_path: Path, content: bytes, expected: str) -> None:
    path = tmp_path / "secret"
    path.write_bytes(content)
    assert resolve(f"file:{path}").get_secret_value() == expected


@pytest.mark.parametrize("content", [b"key\n\n", b" key\n", b"key \n"])
def test_a_padded_secret_file_is_refused_not_trimmed(tmp_path: Path, content: bytes) -> None:
    path = tmp_path / "secret"
    path.write_bytes(content)
    with pytest.raises(GatewayConfigError, match="starts or ends with whitespace") as caught:
        resolve(f"file:{path}")
    assert str(path) in str(caught.value)


@pytest.mark.parametrize("value", ["key ", " key", "key\n"])
def test_a_padded_secret_variable_is_refused_not_trimmed(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv("PADDED_SECRET", value)
    with pytest.raises(GatewayConfigError, match="PADDED_SECRET starts or ends with whitespace"):
        resolve("env:PADDED_SECRET")


def test_an_unreadable_file_says_why(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_: object, **__: object) -> str:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(Path, "read_text", refuse)
    with pytest.raises(GatewayConfigError, match="Permission denied"):
        resolve(f"file:{tmp_path / 'secret'}")


def test_a_missing_or_empty_file_is_an_error_naming_it(tmp_path: Path) -> None:
    with pytest.raises(GatewayConfigError, match="cannot read the secret file"):
        resolve(f"file:{tmp_path / 'absent'}")
    (tmp_path / "binary").write_bytes(b"\xff\xfe\x00")
    with pytest.raises(GatewayConfigError, match="cannot read the secret file"):
        resolve(f"file:{tmp_path / 'binary'}")
    (tmp_path / "empty").write_text(" \n", encoding="utf-8")
    with pytest.raises(GatewayConfigError, match="is empty"):
        resolve(f"file:{tmp_path / 'empty'}")


@pytest.mark.parametrize(
    ("reference", "expected"),
    [
        ("tvly-literal-secret", "must be a reference"),
        ("env:NOT-A-NAME", "env: must name an environment variable"),
        ("file:secrets/master", "file: must give an absolute path"),
    ],
)
def test_malformed_references_are_refused(reference: str, expected: str) -> None:
    with pytest.raises(ValueError, match=expected) as caught:
        resolve(reference, {})
    assert reference not in str(caught.value)
