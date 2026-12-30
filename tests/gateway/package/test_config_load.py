"""gateway.yaml loading: what an operator writes is accepted, locked, and refused with a clear reason."""

from __future__ import annotations

import copy
import pickle
from pathlib import Path

import pytest

from tests.gateway.package.conftest import EXAMPLE, WriteConfig, config_error
from web_router_gateway.config import load_config
from web_router_gateway.config.loader import read_document
from web_router_gateway.errors import GatewayConfigError


def test_the_design_example_loads_with_every_section(write_config: WriteConfig) -> None:
    loaded = load_config(write_config(EXAMPLE), environ={})
    config = loaded.config
    assert config.server.data.host == "0.0.0.0"
    assert [lane.id for lane in config.lanes] == ["live", "bulk"]
    assert config.teams[0].budgets[0].limit_usd == 200
    assert config.credentials[2].values["api_key"] == "file:/run/secrets/nimble_bulk"
    assert config.routing.profiles[0].router == "cheapest_first"


def test_no_file_means_loopback_defaults_and_nothing_locked() -> None:
    loaded = load_config(environ={})
    assert loaded.path is None
    assert (loaded.config.server.data.host, loaded.config.server.data.port) == ("127.0.0.1", 4000)
    assert (loaded.config.server.admin.host, loaded.config.server.admin.port) == ("127.0.0.1", 4001)
    assert loaded.config.keyless is False
    assert loaded.locked == frozenset()


def test_the_config_variable_names_the_file(write_config: WriteConfig) -> None:
    path = write_config("keyless: true\n")
    assert load_config(environ={"WEB_ROUTER_GATEWAY_CONFIG": str(path)}).config.keyless is True


def test_the_file_locks_its_sections_and_each_entry_it_defines(write_config: WriteConfig) -> None:
    loaded = load_config(write_config(EXAMPLE), environ={})
    assert loaded.is_locked("server") and loaded.is_locked("routing")
    assert loaded.is_locked("credential_sets", "default")
    assert loaded.is_locked("credentials", "tavily-main")
    # The database may add credentials and teams of its own; only the file's entries are locked.
    assert not loaded.is_locked("credentials")
    assert not loaded.is_locked("credentials", "added-later")
    assert not loaded.is_locked("logging")


def test_an_empty_file_is_all_defaults(write_config: WriteConfig) -> None:
    assert load_config(write_config(""), environ={}).config.server.data.port == 4000


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("serverr: {}\n", "serverr: Extra inputs are not permitted"),
        ("server:\n  data: {host: a, port: 1}\n  data: {host: b, port: 2}\n", "duplicate key 'data' at line 3"),
        (
            "a: &a {port: 1}\nb: &b {port: 2}\nserver:\n  data:\n    <<: *a\n    <<: *b\n",
            "duplicate key '<<' at line 6",
        ),
        ("- just\n- a list\n", "the top level must be a mapping"),
        ("server: [unclosed\n", "invalid YAML at line 2"),
        ("server: &x [*x]\n", "an alias refers to the block that defines it"),
        ("server: " + "[" * 5000 + "]" * 5000 + "\n", "blocks nest too deeply"),
        ("server:\n  ? [1]\n  : x\n", "found unhashable key"),
        ("server: {data: {host: h, port: 70000}}\n", "server.data.port"),
        ("logging: {level: LOUD}\n", "logging.level"),
    ],
)
def test_malformed_files_are_refused_with_where(write_config: WriteConfig, text: str, expected: str) -> None:
    assert expected in config_error(write_config, text)


_PASTED = "Pasted0Key9Value"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (f"server:\n  {_PASTED}: 1\n  {_PASTED}: 2\n", "duplicate key (hidden) at line 3"),
        ("server:\n  73519: 1\n  73519: 2\n", "duplicate key (hidden) at line 3"),
        (f"server: {{data: {{port: !!int {_PASTED}}}}}\n", "cannot read the configuration file"),
        (f"server: *{_PASTED}\n", "found undefined alias (hidden)"),
        (f"server: {{{_PASTED}: 1}}\n", "server.(hidden): Extra inputs are not permitted"),
        (f"credentials: [{{id: c, vendor: v, values: {{{_PASTED}: 1}}}}]\n", "credentials.0.values.(hidden)"),
        ("server: {73519: 1}\n", "server.(hidden): Keys should be strings"),
        ("credentials: [{id: c, vendor: v, values: {73519: 'env:K'}}]\n", "credentials.0.values.(hidden)"),
    ],
)
def test_a_secret_pasted_as_a_key_or_alias_is_never_printed(
    write_config: WriteConfig, text: str, expected: str
) -> None:
    message = config_error(write_config, text)
    assert expected in message and _PASTED not in message and "73519" not in message


@pytest.mark.parametrize("content", [b"keyless: \xe9\n", b"keyless: true\x07\n"])
def test_an_unreadable_file_is_an_error_not_a_traceback(tmp_path: Path, content: bytes) -> None:
    path = tmp_path / "gateway.yaml"
    path.write_bytes(content)
    with pytest.raises(GatewayConfigError, match="cannot read the configuration file"):
        load_config(path, environ={})


def test_merge_keys_reuse_a_block_and_may_override_it(write_config: WriteConfig) -> None:
    base = "  - &base {id: live, sets: [{set: s}]}\n"
    text = _SETS + "lanes:\n" + base + "  - {<<: *base, id: bulk}\n"
    lanes = load_config(write_config(text), environ={}).config.lanes
    assert [(lane.id, lane.sets[0].set) for lane in lanes] == [("live", "s"), ("bulk", "s")]


def test_a_merged_block_may_itself_merge_and_override(write_config: WriteConfig) -> None:
    # The shallower mapping merges the deeper anchor first, and PyYAML flattens that anchor in place.
    text = "a: {b: {c: &d {<<: {port: 1}, port: 2}}}\nserver: {data: {<<: *d}}\n"
    assert read_document(write_config(text))["server"] == {"data": {"port": 2}}


@pytest.mark.parametrize("name", ["absent.yaml", ""])  # "" names the directory itself
def test_a_missing_file_or_a_directory_is_an_error_not_defaults(tmp_path: Path, name: str) -> None:
    with pytest.raises(GatewayConfigError, match="not found"):
        load_config(tmp_path / name, environ={})


def test_a_pasted_secret_is_refused_without_being_repeated(write_config: WriteConfig) -> None:
    secret = "pasted-literal-NEVER-PRINT-THIS"
    message = config_error(
        write_config, f"credentials:\n  - {{id: t, vendor: tavily, values: {{api_key: {secret}}}}}\n"
    )
    assert "credentials.0.values.api_key: must be a reference" in message
    assert secret not in message


_CREDENTIALS = "credentials: [{id: c, vendor: v, values: {k: 'env:K'}}]\n"
_SETS = _CREDENTIALS + "credential_sets: [{id: s, members: [c]}, {id: s2, members: [c]}]\n"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("credential_sets: [{id: s, members: [nobody]}]\n", "credential_sets.s.members names 'nobody'"),
        ("credential_sets: [{id: s, members: []}]\n", "credential_sets.0.members"),
        ("lanes: [{id: l, sets: [{set: nothing}]}]\n", "lanes.l.sets names 'nothing'"),
        ("teams: [{id: t, lane: nowhere}]\n", "teams.t.lane names 'nowhere'"),
        ("teams: [{id: t}, {id: t}]\n", "teams: duplicate id 't'"),
        (
            "credentials: [{id: c, vendor: v, values: {k: 'env:K'}}, {id: c, vendor: w, values: {k: 'env:K'}}]\n",
            "credentials: duplicate id 'c'",
        ),
        (
            _CREDENTIALS + "credential_sets: [{id: s, members: [c]}, {id: s, members: [c]}]\n",
            "credential_sets: duplicate id 's'",
        ),
        (_SETS + "lanes: [{id: l, sets: [{set: s}]}, {id: l, sets: [{set: s}]}]\n", "lanes: duplicate id 'l'"),
        (
            "routing: {profiles: [{id: p, router: cheapest_first}, {id: p, router: cheapest_first}]}\n",
            "duplicate id 'p'",
        ),
        ("lanes: [{id: l, sets: []}]\n", "lanes.0.sets"),
        ("credentials: [{id: c, vendor: v, values: {}}]\n", "credentials.0: give a credential either values"),
        ("teams: [{id: Has Spaces}]\n", "teams.0.id"),
    ],
)
def test_ids_must_be_unique_and_resolve(write_config: WriteConfig, text: str, expected: str) -> None:
    assert expected in config_error(write_config, text)


def test_a_null_counts_as_left_out_at_any_depth(write_config: WriteConfig) -> None:
    loaded = load_config(
        write_config(
            "server: {data: {port: null}}\nlogging: {}\ndatabase: {url: null}\n"
            "credentials:\nteams: [{id: t, budgets: null}]\n"
        ),
        environ={},
    )
    assert loaded.config.server.data.port == 4000 and loaded.config.credentials == ()
    assert loaded.config.teams[0].budgets == ()
    assert loaded.locked == frozenset({"teams.t"})


def test_one_key_locks_its_whole_section(write_config: WriteConfig) -> None:
    assert load_config(write_config("server: {data: {port: 4100}}\n"), environ={}).locked == frozenset({"server"})


def test_a_locked_credential_reference_cannot_be_replaced(write_config: WriteConfig) -> None:
    values = load_config(write_config(EXAMPLE), environ={}).config.credentials[0].values
    with pytest.raises(TypeError):
        values["api_key"] = "env:SOMETHING_ELSE"
    with pytest.raises(TypeError):
        values.update(api_key="env:SOMETHING_ELSE")


def test_a_loaded_config_copies_and_pickles_unchanged(write_config: WriteConfig) -> None:
    config = load_config(write_config(EXAMPLE), environ={}).config
    for copied in (copy.deepcopy(config), pickle.loads(pickle.dumps(config))):
        assert copied == config
        with pytest.raises(TypeError):
            copied.credentials[0].values["api_key"] = "env:SOMETHING_ELSE"
