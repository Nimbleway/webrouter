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
    f"{ENV_PREFIX}CLIENT_IP_MODE": ("server", "client_ip", "mode"),
    f"{ENV_PREFIX}TRUSTED_PROXIES": ("server", "client_ip", "trusted_proxies"),
    f"{ENV_PREFIX}DATA_DIR": ("data_dir",),
    f"{ENV_PREFIX}LOG_LEVEL": ("logging", "level"),
}
ENV_LISTS = frozenset({f"{ENV_PREFIX}TRUSTED_PROXIES"})
# A secret's variable never puts its value into the configuration, only a reference to itself.
ENV_SECRETS: dict[str, tuple[str, ...]] = {
    f"{ENV_PREFIX}DATABASE_URL": ("database", "url"),
    f"{ENV_PREFIX}MASTER_KEY": ("secrets", "master_key"),
}

REF_ENV = "env:"
REF_FILE = "file:"

# Sections whose entries carry an id; each entry defined in gateway.yaml is locked on its own.
ID_SECTIONS = ("credentials", "credential_sets", "lanes", "teams")

MSG_NOT_A_REFERENCE = "must be a reference, env:NAME or file:/absolute/path, never the secret itself"
MSG_VALUES_OR_STORED = "give a credential either values, as references, or stored: true"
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
MSG_TOO_DEEP = "{path}: blocks nest too deeply, or an alias refers to the block that defines it"
MSG_DUPLICATE_KEY = "{path}: duplicate key {key} at line {line}"
HIDDEN = "(hidden)"
MSG_INVALID = "{source}: {count} problem(s)\n{problems}"
MSG_ENV_CONFLICT = "{name} disagrees with {field} in gateway.yaml; remove one of them"
MSG_DUPLICATE_ID = "duplicate id {id!r}"
MSG_DUPLICATE_PERIOD = "two budgets for one period {id!r}; give each period one limit"
MSG_UNKNOWN_ID = "{field} names {id!r}, which {section} does not define"
MSG_LANE_VENDORS = (
    "{field}: every set of a lane must hold the same vendors, since any of them may serve a call; "
    "these differ from {first}: {others}"
)
MSG_BROWSER_DOMAINS = (
    "browser.enabled is true but the Gateway does not enforce policy.default.domains; remove its rules, "
    "or set browser.enabled to false"
)
MSG_BROWSER_WORKERS = "sessions on browser workers need both 'workers' in browser.vendors and a browser.workers section"
MSG_TRUST_ALL = "{entry} trusts every address; list the proxies themselves"
MSG_FORWARDED_NEEDS_PROXIES = "forwarded mode needs at least one trusted proxy"
MSG_NOT_A_NUMBER = "must be a number, not true or false"
MSG_BAD_UNPRICED = "must be deny, unmetered or flat:<price in USD>"
MSG_VENDOR_TIMEOUT_TOO_LONG = (
    "vendor_seconds.{method} ({seconds:g}) must be below call_seconds, or no fallback has time"
)
# Does not repeat the value, which could be a pasted secret.
MSG_BAD_TIMEZONE = "must be a time zone name in its exact spelling, such as Europe/Berlin"
