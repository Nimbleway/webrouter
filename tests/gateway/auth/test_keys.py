"""The key format is checked locally: shape, plane prefix and checksum, before any database read."""

from __future__ import annotations

import hashlib
from collections.abc import Callable

import pytest

from web_router_gateway.auth import Plane, generate, parse
from web_router_gateway.auth.keys import SECRET_CHARS, hash_secret, mask, same_hash


@pytest.mark.parametrize("plane", list(Plane))
def test_a_generated_key_parses_back_to_its_parts(plane: Plane) -> None:
    new = generate(plane)
    parsed = parse(new.token)
    assert parsed is not None
    assert (parsed.plane, parsed.kid, parsed.secret_hash) == (plane, new.kid, new.secret_hash)
    prefix, kid, secret, crc = new.token.split("_")
    assert prefix == plane.value
    assert (len(kid), len(secret), len(crc)) == (12, 52, 6)  # the published format, not the module constants


def test_every_key_is_new() -> None:
    first, second = generate(Plane.DATA), generate(Plane.DATA)
    assert first.kid != second.kid and first.secret_hash != second.secret_hash


def test_rotation_keeps_the_kid_and_changes_the_secret() -> None:
    old = generate(Plane.DATA)
    new = generate(Plane.DATA, old.kid)
    assert new.kid == old.kid and new.secret_hash != old.secret_hash


@pytest.mark.parametrize("position", ["kid", "secret", "crc"])
def test_one_changed_character_fails_the_checksum(position: str) -> None:
    token = generate(Plane.DATA).token
    prefix, kid, secret, crc = token.split("_")
    parts = {"kid": kid, "secret": secret, "crc": crc}
    original = parts[position]
    parts[position] = ("b" if original[0] == "a" else "a") + original[1:]
    assert parse(f"{prefix}_{parts['kid']}_{parts['secret']}_{parts['crc']}") is None


def test_the_plane_prefix_is_covered_by_the_checksum() -> None:
    token = generate(Plane.ADMIN).token
    assert parse("wrk" + token[3:]) is None


@pytest.mark.parametrize(
    "mangle",
    [
        lambda t: t.upper(),
        lambda t: t + "a",
        lambda t: t[:-1],
        lambda t: " " + t,
        lambda t: t.replace("_", "-"),
        lambda t: "sk" + t[3:],
        lambda t: "",
    ],
    ids=["uppercase", "longer", "shorter", "leading-space", "dashes", "other-prefix", "empty"],
)
def test_malformed_keys_do_not_parse(mangle: Callable[[str], str]) -> None:
    assert parse(mangle(generate(Plane.DATA).token)) is None


@pytest.mark.parametrize(
    "shorten",
    [str, str.upper, lambda t: t[:-1], lambda t: t[:-7], lambda t: t[:33]],
    ids=["complete", "uppercase", "short-checksum", "no-checksum", "short-secret"],
)
def test_a_masked_key_keeps_only_its_public_part(shorten: Callable[[str], str]) -> None:
    new = generate(Plane.DATA)
    assert mask(f"ci {shorten(new.token)}, ana").lower() == f"ci wrk_{new.kid}_***, ana"


@pytest.mark.parametrize(
    ("start", "end", "shown"), [(0, 1, "rk_{}_***"), (8, 9, "wrk_{}_***")], ids=["short-prefix", "short-id"]
)
def test_an_incomplete_key_is_masked(start: int, end: int, shown: str) -> None:
    new = generate(Plane.DATA)
    kid = new.kid if start == 0 else new.kid[:4] + new.kid[5:]
    assert mask(new.token[:start] + new.token[end:]) == shown.format(kid)


@pytest.mark.parametrize(
    "name",
    [
        "ci",
        "wrk_integrations_team",
        "ana@example.com",
        "3f2b8c1e-7a4d-4e6f-9b0a-5c2d1e8f7a6b",
        hashlib.sha256(b"ci").hexdigest(),
        "reporting-service-for-the-european-integrations-team",
    ],
)
def test_an_ordinary_name_is_not_masked(name: str) -> None:
    assert mask(name) == name


def test_the_secret_never_shows_in_repr() -> None:
    new = generate(Plane.DATA)
    parsed = parse(new.token)
    _, _, secret, _ = new.token.split("_")
    assert secret not in repr(parsed) and secret not in repr(new)
    assert new.token not in repr(new)


def test_hash_comparison() -> None:
    digest = hash_secret("a" * SECRET_CHARS)
    assert same_hash(digest, digest)
    assert not same_hash(digest, hash_secret("b" * SECRET_CHARS))
    assert not same_hash(None, digest)
