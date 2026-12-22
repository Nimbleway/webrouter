"""Names and messages of the encrypted credential store. No message holds a secret."""

from __future__ import annotations

from web_router_gateway.constants import PROG

KEY_BYTES = 32
KEY_FILE = "master.key"
"""The master key's file in the data folder, when ``secrets.master_key`` names no other."""

MSG_BAD_KEY = f"the master key must be {KEY_BYTES} random bytes in base64, as `openssl rand -base64 32` prints"
MSG_KEY_UNSET = "set secrets.master_key: a Gateway on PostgreSQL never creates a master key itself"
MSG_KEY_CREATED = "created the master key file {path}; it sits beside the database, so back it up separately"
MSG_KEY_EXPOSED = "other users can read the master key file {path}; make it private with chmod 600"
MSG_KEY_NOT_CREATED = "cannot create the master key file {path}: {reason}"
MSG_KEY_LOST = (
    "the database holds credentials encrypted with a master key that cannot be used: {reason}. "
    "The Gateway never replaces that key; if it is lost, restore it from its backup"
)
MSG_KEY_WRONG = "the master key is not the one this database was encrypted with; restore that key from its backup"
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
    "Check that the master key opens every `stored: true` credential of gateway.yaml. "
    "Run it on a restored database before sending traffic."
)
MSG_NOT_A_STORED_CREDENTIAL = "gateway.yaml defines no credential with that id and `stored: true`"
MSG_BAD_NAMES = "give each value's name once, such as api_key; never the value itself"
MSG_NO_HIDDEN_PROMPT = "this terminal cannot hide what is typed; pipe the values in on standard input"
MSG_NOTHING_TYPED = "the prompt was closed before a value was typed"
MSG_LINE_COUNT = "standard input must hold exactly one line per name"
MSG_EMPTY_VALUE = "the value of {name} is empty"
MSG_STORED = "stored credential {id}, encrypted"
MSG_ALL_OPEN = "the master key opens all {count} stored credentials"
MSG_FAILED = "credential {id}: {reason}"
