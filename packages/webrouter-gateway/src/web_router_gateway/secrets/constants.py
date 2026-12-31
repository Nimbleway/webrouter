"""Names and messages of the encrypted credential store. No message holds a secret."""

from __future__ import annotations

from web_router_gateway.constants import PROG

KEY_BYTES = 32

MSG_BAD_KEY = f"secrets.{{setting}} must be {KEY_BYTES} random bytes in base64, as `openssl rand -base64 32` prints"
MSG_KEY_UNSET = (
    "set secrets.master_key to an env: or file: reference that holds "
    f"{KEY_BYTES} random bytes in base64, as `openssl rand -base64 32` prints, "
    "or restore the key this database already uses"
)
MSG_KEY_LOST = (
    "the database holds encrypted credentials, but a master key setting cannot be used: {reason}. "
    "The Gateway never creates a key; if the one this database uses is lost, restore it from its backup"
)
MSG_KEY_WRONG = (
    "the master key is not the one this database was encrypted with; restore that key from its backup, "
    "or, to change keys, give it as secrets.previous_master_key. "
    "If the key was already rotated, set secrets.master_key to the new one"
)
MSG_KEYS_WRONG = (
    "neither secrets.master_key nor secrets.previous_master_key is the key this database was encrypted with; "
    "restore that key from its backup"
)
MSG_NO_CHECK = "the database holds encrypted credentials but no master key check; restore it from a backup"
MSG_NO_VAULT = (
    "gateway.yaml marks a credential `stored: true`, but the database holds none; "
    f"store it with `{PROG} set-credential`"
)
MSG_NO_ENGINE = "gateway.yaml marks a credential `stored: true`, but the pool was given no database to read it from"
MSG_NOT_STORED = f"no secret is stored for this credential; store it with `{PROG} set-credential`"
MSG_DAMAGED = f"the stored credential does not decrypt; store it again with `{PROG} set-credential`"
MSG_DATABASE = "the database refused the encrypted credentials ({kind})"

SET_HELP = "Encrypt one credential's secret values into the database, replacing any it held."
SET_DESCRIPTION = (
    f"{SET_HELP} gateway.yaml must define the credential with `stored: true`. Values are typed at a "
    "hidden prompt, or read from standard input, one line per NAME; never pass one as an argument."
)
CHECK_HELP = (
    "Check that the configured master keys open every `stored: true` credential of gateway.yaml, "
    "and that each value is valid UTF-8. "
    "Run it on a restored database before sending traffic."
)
ROTATE_HELP = (
    "Rewrap every stored credential from secrets.previous_master_key to secrets.master_key, all of them or none. "
    "Run it once every replica has both keys; on SQLite, stop the Gateway first."
)
MSG_ROTATED = "moved all {count} stored credentials to secrets.master_key"
MSG_ALREADY_ROTATED = "the database already uses secrets.master_key, so nothing was changed"
MSG_NOTHING_TO_ROTATE = "the database holds no encrypted credential, so nothing was changed"
MSG_ROTATE_DAMAGED = (
    "credential {id} does not decrypt, so nothing was changed; "
    f"store it again with `{PROG} set-credential`, defining it in gateway.yaml first if it is gone, then rotate again"
)
MSG_NOT_A_STORED_CREDENTIAL = "gateway.yaml defines no credential with that id and `stored: true`"
MSG_BAD_NAMES = "give each value's name once, such as api_key; never the value itself"
MSG_NO_HIDDEN_PROMPT = "this terminal cannot hide what is typed; pipe the values in on standard input"
MSG_NOTHING_TYPED = "the prompt was closed before a value was typed"
MSG_LINE_COUNT = "standard input must hold exactly one line per name"
MSG_EMPTY_VALUE = "the value of {name} is empty"
MSG_NOT_UTF8 = "a value holds a byte that is not UTF-8, so nothing was stored"
MSG_STORED_NOT_UTF8 = f"a stored value holds a byte that is not UTF-8; store it again with `{PROG} set-credential`"
MSG_STORED = "stored credential {id}, encrypted"
MSG_ALL_OPEN = "the configured master keys open all {count} stored credentials"
MSG_NONE_CHECKED = "gateway.yaml marks no credential `stored: true`, so nothing was checked"
MSG_FAILED = "credential {id}: {reason}"
