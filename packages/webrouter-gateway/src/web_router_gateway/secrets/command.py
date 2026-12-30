"""``set-credential``, ``check-credentials`` and ``rotate-master-key``: the operator's commands on the store."""

from __future__ import annotations

import argparse
import getpass
import io
import sys
import warnings
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Connection

from web_router_gateway.audit.recorder import CLI, perform
from web_router_gateway.config import GatewayConfig, load_config
from web_router_gateway.config.refs import all_utf8, exact
from web_router_gateway.constants import PROG
from web_router_gateway.secrets.constants import (
    MSG_ALL_OPEN,
    MSG_ALREADY_ROTATED,
    MSG_BAD_NAMES,
    MSG_EMPTY_VALUE,
    MSG_FAILED,
    MSG_LINE_COUNT,
    MSG_NO_HIDDEN_PROMPT,
    MSG_NONE_CHECKED,
    MSG_NOT_A_STORED_CREDENTIAL,
    MSG_NOT_STORED,
    MSG_NOT_UTF8,
    MSG_NOTHING_TO_ROTATE,
    MSG_NOTHING_TYPED,
    MSG_ROTATED,
    MSG_STORED,
    MSG_STORED_NOT_UTF8,
    SET_DESCRIPTION,
)
from web_router_gateway.secrets.vault import SecretsError, Vault, bootstrap, unlock
from web_router_gateway.storage.errors import GatewayStoreError
from web_router_gateway.storage.store import Store, open_store

EXIT_FAILED = 1


def configure_set(parser: argparse.ArgumentParser) -> None:
    parser.description = SET_DESCRIPTION
    parser.add_argument("id", metavar="ID", help="the credential's id in gateway.yaml")
    parser.add_argument("names", metavar="NAME", nargs="+", help="a value's name, such as api_key")


def run_set(args: argparse.Namespace) -> int:
    config = load_config(args.config).config
    if args.id not in _stored_ids(config):
        raise SecretsError(MSG_NOT_A_STORED_CREDENTIAL)
    names: list[str] = args.names
    if len(set(names)) != len(names) or not all(name.isidentifier() for name in names):
        raise SecretsError(MSG_BAD_NAMES)
    try:
        values = dict(zip(names, _typed(names), strict=True))
    except UnicodeDecodeError:
        raise SecretsError(MSG_NOT_UTF8) from None
    if not all_utf8(values.values()):  # typed at the prompt, where some locales let the byte through
        raise SecretsError(MSG_NOT_UTF8)
    for name, value in values.items():
        if not value.strip():
            raise SecretsError(MSG_EMPTY_VALUE.format(name=name))
        exact(value, f"the value of {name}")
    with _opened(config) as store:

        def write(connection: Connection, credential_id: str) -> None:
            bootstrap(connection, config).write(credential_id, values, connection)

        perform(store.engine, CLI, "credential.write", write, args.id)
    print(f"{PROG}: {MSG_STORED.format(id=args.id)}")
    return 0


def run_check(args: argparse.Namespace) -> int:
    config = load_config(args.config).config
    stored = _stored_ids(config)
    failed = 0
    with _opened(config) as store:
        vault = unlock(store.engine, config)
        for credential_id in stored:
            if reason := _refusal(vault, credential_id):
                failed += 1
                print(f"{PROG}: {MSG_FAILED.format(id=credential_id, reason=reason)}", file=sys.stderr)
    if failed:
        return EXIT_FAILED
    print(f"{PROG}: {MSG_ALL_OPEN.format(count=len(stored)) if stored else MSG_NONE_CHECKED}")
    return 0


def run_rotate(args: argparse.Namespace) -> int:
    config = load_config(args.config).config
    with _opened(config) as store:
        vault = unlock(store.engine, config)
        if vault is None:
            message = MSG_NOTHING_TO_ROTATE
        else:
            try:
                message = MSG_ROTATED.format(count=perform(store.engine, CLI, "master_key.rotate", _rotate, vault))
            except _AlreadyRotated:
                message = MSG_ALREADY_ROTATED
    print(f"{PROG}: {message}")
    return 0


class _AlreadyRotated(Exception):
    """Ends the transaction without an audit row: the database already uses the first key."""


def _rotate(connection: Connection, vault: Vault) -> int:
    count = vault.rotate(connection)
    if count is None:
        raise _AlreadyRotated
    return count


def _refusal(vault: Vault | None, credential_id: str) -> str | None:
    """Why the credential cannot be used, or ``None`` when it can."""
    if vault is None:
        return MSG_NOT_STORED
    try:
        values = vault.read(credential_id)
    except SecretsError as exc:
        return str(exc)
    return None if all_utf8(values.values()) else MSG_STORED_NOT_UTF8


def _stored_ids(config: GatewayConfig) -> list[str]:
    return [credential.id for credential in config.credentials if credential.stored]


@contextmanager
def _opened(config: GatewayConfig) -> Iterator[Store]:
    try:
        with open_store(config) as store:
            yield store
    except GatewayStoreError as exc:
        raise SecretsError(str(exc)) from None


def _typed(names: list[str]) -> list[str]:
    """One value per name: from a hidden prompt on a terminal, else one line each of standard input, as UTF-8."""
    if not sys.stdin.isatty():
        if isinstance(sys.stdin, io.TextIOWrapper):  # else a Latin-1 locale would read any byte as a character
            sys.stdin.reconfigure(encoding="utf-8", errors="strict")
        lines = sys.stdin.read().removeprefix("\ufeff").removesuffix("\n").split("\n")  # no byte order mark
        if len(lines) != len(names):
            raise SecretsError(MSG_LINE_COUNT)
        return lines
    with warnings.catch_warnings():
        # getpass only warns before it reads with the typing visible; refuse instead.
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            return [getpass.getpass(f"{name}: ") for name in names]
        except getpass.GetPassWarning:
            raise SecretsError(MSG_NO_HIDDEN_PROMPT) from None
        except EOFError:
            raise SecretsError(MSG_NOTHING_TYPED) from None
