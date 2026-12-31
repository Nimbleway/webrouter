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

# The methods a routing profile can order; a live_data call always names its vendor.
ROUTED_METHODS = frozenset({"search", "extract", "answer"})

MSG_NOT_A_REFERENCE = "must be a reference, env:NAME or file:/absolute/path, never the secret itself"
MSG_VALUES_OR_STORED = "give a credential either values, as references, or stored: true"
MSG_PROFILE_KEY_OPTION = "routing profile options cannot hold api_key or api_key_env; give the profile a secret"
MSG_PROFILE_AUTO = (
    "routing profile {id}: auto is the order a team gets with no profile; it is not a profile's id or router"
)
MSG_PROFILE_NAME_SPACES = "routing profile {id}: a router name has spaces around it"
MSG_PROFILE_SECRET_UNUSED = (
    "routing profile {id}: it has a secret but no remote, llm, gemini or systemone router to use it"
)
MSG_PROFILE_UNBUILT = "routing profile {id}: its router cannot be built from its router and options names and values"
MSG_PROFILE_UNASKED = (
    "routing profile {id}: its router is not asked about search, extract or answer calls, so it would order none of "
    "a team's calls; use one that is, such as optimize_for"
)
MSG_PROFILE_NO_SECRET = "routing profile {id}: its decider needs a key; give the profile a secret reference"
MSG_PROFILE_NESTED = "routing profile {id}: a member of its fallback is itself a fallback; list its members instead"
MSG_PROFILE_TWO_KEYED = "routing profile {id}: two of its members take a key; give each its own profile"
MSG_PROFILE_UNPRICED = (
    "routing profile {id}: each network router in it needs decision_cost_usd in its options: what one decision "
    "costs in US dollars, 0 or more"
)
MSG_DECISION_NOT_HELD = "the decider was not asked: no call held the price of its decision"
HOLD_WAIT_S = 0.5
"""Seconds a priced router has, on top of its decider's own limit, to write the hold of its decision."""
LOG_HOLD_TOO_SLOW = "a priced decider was not asked: writing its hold took the router's time; the hold is given back"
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
MSG_TRUST_ALL = "{entry} trusts every address; list the proxies themselves"
MSG_FORWARDED_NEEDS_PROXIES = "forwarded mode needs at least one trusted proxy"
MSG_NOT_A_NUMBER = "must be a number, not true or false"
MSG_BAD_UNPRICED = "must be deny, unmetered or flat:<price in USD>"
MSG_VENDOR_TIMEOUT_TOO_LONG = (
    "vendor_seconds.{method} ({seconds:g}) must be below call_seconds, or no fallback has time"
)
# Does not repeat the value, which could be a pasted secret.
MSG_BAD_TIMEZONE = "must be a time zone name in its exact spelling, such as Europe/Berlin"
