"""Names and messages shared across the Gateway package."""

from __future__ import annotations

DISTRIBUTION = "webrouter-gateway"
PROG = "webrouter-gateway"

ENV_PREFIX = "WEB_ROUTER_GATEWAY_"
ENV_CONFIG = f"{ENV_PREFIX}CONFIG"

# A variable that sets one field when gateway.yaml leaves it out; the path is where it lands.
ENV_FIELDS: dict[str, tuple[str, ...]] = {
    f"{ENV_PREFIX}HOST": ("server", "data", "host"),
    f"{ENV_PREFIX}PORT": ("server", "data", "port"),
    f"{ENV_PREFIX}ADMIN_HOST": ("server", "admin", "host"),
    f"{ENV_PREFIX}ADMIN_PORT": ("server", "admin", "port"),
    f"{ENV_PREFIX}PUBLIC_URL": ("server", "public_url"),
    f"{ENV_PREFIX}CLIENT_IP_MODE": ("server", "client_ip", "mode"),
    f"{ENV_PREFIX}TRUSTED_PROXIES": ("server", "client_ip", "trusted_proxies"),
    f"{ENV_PREFIX}DATA_DIR": ("data_dir",),
    f"{ENV_PREFIX}LOG_LEVEL": ("logging", "level"),
    f"{ENV_PREFIX}LOG_FORMAT": ("logging", "format"),
}
ENV_LISTS = frozenset({f"{ENV_PREFIX}TRUSTED_PROXIES"})
# A secret's variable never puts its value into the configuration, only a reference to itself.
ENV_SECRETS: dict[str, tuple[str, ...]] = {
    f"{ENV_PREFIX}DATABASE_URL": ("database", "url"),
    f"{ENV_PREFIX}REDIS_URL": ("redis", "url"),
    f"{ENV_PREFIX}MASTER_KEY": ("secrets", "master_key"),
}
ENV_MASTER_KEY_FILE = f"{ENV_PREFIX}MASTER_KEY_FILE"

REF_ENV = "env:"
REF_FILE = "file:"

# Sections whose entries carry an id; each entry defined in gateway.yaml is locked on its own.
ID_SECTIONS = ("credentials", "credential_sets", "lanes", "teams")

MSG_NOT_A_REFERENCE = "must be a reference, env:NAME or file:/absolute/path, never the secret itself"
MSG_BAD_ENV_NAME = "env: must name an environment variable (letters, digits and underscores)"
MSG_BAD_FILE_PATH = "file: must give an absolute path"
MSG_ENV_UNSET = "{name} is not set or is empty"
MSG_FILE_UNREADABLE = "cannot read the secret file {path}: {reason}"
MSG_SECRET_PADDED = "{source} starts or ends with whitespace; remove it, since a secret is used exactly as written"
MSG_FILE_EMPTY = "the secret file {path} is empty"
MSG_NO_FILE = "configuration file not found: {path}"
MSG_CONFIG_UNREADABLE = "cannot read the configuration file {path}: {reason}"
MSG_BAD_YAML = "{path}: invalid YAML at line {line}, column {column}: {problem}"
MSG_NOT_A_MAPPING = "{path}: the top level must be a mapping of sections"
MSG_DUPLICATE_KEY = "{path}: duplicate key {key!r} at line {line}"
MSG_INVALID = "{source}: {count} problem(s)\n{problems}"
MSG_ENV_CONFLICT = "{name} disagrees with {field} in gateway.yaml; remove one of them"
MSG_BOTH_MASTER_KEYS = f"set {ENV_PREFIX}MASTER_KEY or {ENV_MASTER_KEY_FILE}, not both"
MSG_DUPLICATE_ID = "duplicate id {id!r}"
MSG_UNKNOWN_ID = "{field} names {id!r}, which {section} does not define"
MSG_TRUST_ALL = "{proxy} trusts every address; list the proxies themselves"
MSG_FORWARDED_NEEDS_PROXIES = "forwarded mode needs at least one trusted proxy"
MSG_BAD_PROXY = "{proxy} is not an IP address or CIDR range"
MSG_NOT_A_NUMBER = "must be a number, not true or false"
MSG_BAD_URL = "must be an http or https URL with a host and a valid port, and no user or password"
MSG_BAD_UNPRICED = "must be deny, unmetered or flat:<price in USD>"
MSG_BAD_ALERT = "each alert is a fraction of the limit, above 0 and at most 1"
MSG_BAD_TIMEZONE = "{zone} is not a known time zone"
