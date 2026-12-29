"""Paths, header names, limits and messages of the REST data plane."""

from __future__ import annotations

from web_router.types import Provider

API_PREFIX = "/v1"
OPERATION_PATH = API_PREFIX + "/{method}"
OPENAPI_PATH = API_PREFIX + "/openapi.json"

HEADER_COST_USD = "X-WebRouter-Cost-Usd"
HEADER_COST_SOURCE = "X-WebRouter-Cost-Source"
HEADER_IDEMPOTENCY_KEY = "Idempotency-Key"
HEADER_RETRY_AFTER = "Retry-After"

DEFAULT_RETRY_AFTER_SECONDS = 1
"""Sent with a retryable refusal that names no delay of its own."""

MAX_BODY_BYTES = 1 << 20
"""A request body larger than this is refused before it is parsed."""

MAX_URLS = 50
"""The most URLs one extract may name: each is resolved before the call is priced."""

VENDOR_FIELD = "vendor"
OLD_VENDOR_FIELD = "provider"
"""What a call named the backend by until ``vendor``: refused, so a caller learns the new name."""
INCLUDE_RAW_FIELD = "include_raw"
RAW_FIELD = "raw"
URLS_FIELD = "urls"
FORMAT_FIELD = "format"
INPUTS_FIELD = "inputs"
FETCHABLE_SCHEMES = ("http:", "https:", "ftp:", "file:", "ws:", "wss:", "gopher:")
"""A live data input that starts with one of these is a URL the call names, and is checked as one: the check
refuses all but a well-formed http(s) URL."""
URL_SLASHES = "/\\"
"""A live data input that starts with two of these, in any mix, is a scheme-relative URL: parsers read either as
the slash before a host. It is checked, and so refused, too."""
URL_TRIMMED = "".join(map(chr, range(0x21)))
"""What a URL parser trims from a URL's ends: control characters and space."""
URL_IGNORED = dict.fromkeys(map(ord, "\t\n\r"))
"""What a URL parser drops anywhere in a URL."""
FAILURES_FIELD = "failures"
ERROR_FIELD = "error"
KIND_FIELD = "kind"
EXTRA_FIELD = "extra"
INPUT_FIELD = "input"
DOCUMENT_FIELD = "document"
UNSUPPORTED_FIELDS = frozenset({"vendor_options", "provider_options", "profile", "prefer", "mode"})
"""Library arguments the Gateway does not take: an untranslated vendor passthrough under either name, a saved browser
identity on the server's disk, a routing preference, which this release does not support yet, and a vendor mode,
which only a pinned vendor ID sets."""
NOT_YET_FIELDS = frozenset({"optimize_for"})
"""Library arguments the Gateway does not take yet: a call's own routing goal."""

LOCAL_FETCH_BACKENDS = frozenset({Provider.LITEPARSE.value, Provider.OBSCURA.value, Provider.YOUTUBE_CAPTIONS.value})
"""Backends that fetch a URL from the Gateway's own host rather than a vendor's network: never run here."""

USD_PER_MICRO_EXPONENT = -6

MSG_BAD_JSON = "send a JSON object with the fields this route documents"
MSG_BODY_TOO_LARGE = "the request body is larger than this route accepts"
MSG_BAD_VALUE = (
    "a value is one the backend does not take, such as auto with a mode or another method's prefix "
    "(auto takes no mode), a mode it lacks, or a field such as query past the backend's limits"
)
MSG_BAD_QUERY = "the query string does not match this route's parameters; see details.errors"
MSG_QUERY_TWICE = "a query parameter is given more than once"
MAX_INPUT_DEPTH = 8
"""How deep a live data run's ``inputs`` may nest lists and objects."""
MAX_INPUT_VALUES = 1000
"""The most values, at every depth, a live data run's ``inputs`` may hold, counting keys, objects and lists."""
MSG_INPUTS_TOO_LARGE = f"inputs may nest at most {MAX_INPUT_DEPTH} deep and hold at most {MAX_INPUT_VALUES} values"
MSG_PART_UNANSWERED = "this part of the backend did not answer"
MAX_SOURCES_PAGE = 100
"""The most sources one catalogue page may ask for."""
MSG_BAD_FIELDS = "the request body does not match this route's schema; see details.errors"
MSG_UNSUPPORTED = "the Gateway does not take {fields}; leave it out"
MSG_NOT_YET = "the Gateway does not take {fields} yet; leave it out"
MSG_RENAMED = "the Gateway takes {new}, not {old}; rename the field"
MSG_BACKEND_UNSUPPORTED = (
    "the backend chosen for this call does not take a field the request sets, or needs one the request leaves out"
)
MSG_IDEMPOTENCY_TWICE = "send at most one Idempotency-Key header"
MSG_TOO_MANY_URLS = f"a call may name at most {MAX_URLS} URLs"
MSG_URL_AMBIGUOUS = "a URL in this request has a host that browsers and servers may read differently"
MSG_URL_NOT_WEB = "every URL must be an http or https URL with a host"
MSG_PRIVATE_ADDRESS = "a URL in this request points at a private, loopback or reserved address"
MSG_LIVE_DATA_BACKEND = (
    "a live data call names the backend that holds its source by its bare name: not 'auto', and no method or mode"
)
MSG_UNKNOWN_SOURCE = "the backend holds no source by this name"
MSG_NO_BACKEND = "no backend this key may use is configured for this call"
MSG_NO_VENDOR_TAKES = (
    "no vendor this key may use takes this call with {fields} set as it is; leave out or change one or more of them"
)
MSG_VENDOR_TAKES_NOT = "{vendor} does not take this call with {fields} set as it is; leave it out or change it"
REASON_UNKNOWN_VENDOR = "unknown_vendor"
REASON_METHOD_NOT_SERVED = "method_not_served"
REASON_NOT_INSTALLED = "not_installed"
REASON_NO_KEY = "no_key"
REASON_NEVER_RUN_HERE = "never_run_here"
"""``details.reason`` of a named vendor that cannot run: codes callers match on."""
MSG_UNKNOWN_VENDOR = "vendor names no backend WebRouter knows; check its spelling"
MSG_METHOD_NOT_SERVED = "{vendor} does not serve {method}"
MSG_NOT_INSTALLED = "this Gateway is missing the package {vendor} needs; ask its admin to install it"
MSG_NO_KEY = "this Gateway holds no key for {vendor}; ask its admin to add one"
MSG_LOCAL_FETCH = "this Gateway never runs {vendor}, which would fetch pages from the Gateway's own host"
MSG_NAME_ANOTHER = ". Name another vendor"
MSG_OR_NAME_NONE = ", or leave vendor out so the Gateway picks one"
MSG_NO_VENDOR = (
    "no vendor this key may use serves {method}; ask the Gateway's admin to add a key for a vendor that does, or to "
    "allow this key to use one"
)
MSG_ROUTE_NOT_FOUND = "no route at this path; see /v1/openapi.json"
MSG_HTTP_METHOD = "this route does not take that HTTP method; see /v1/openapi.json"
MSG_INTERNAL = "the Gateway failed to serve this request"
MSG_STOPPING = "the Gateway stopped before this call finished; the backend may already have run it and charged for it"
MSG_STOPPING_READ = "the Gateway stopped before this read finished; try it again"
MSG_STOPPING_KEYS = "the Gateway stopped before it answered; list your keys, as one may have been made or deleted"
CUT_OFF_AT_STOP = "Task cancelled, timeout graceful shutdown exceeded"
"""The message uvicorn cancels a request with once a stop's grace runs out; no other cancellation carries it."""
BACKEND_WORDS = frozenset({"error", "_errors", "warnings", "_warnings"})
"""The keys under which a live data backend puts its own words in ``extra`` or ``document``: Bright Data's failed
inputs, Oxylabs' parser notes, Nimble's warnings."""
MSG_WITHHELD = "withheld: the backend's own words; see error_code where given"
MSG_FAILURE = "the backend could not return this URL ({kind}); see kind"
"""Stands in for a failed URL's text: the caller gets a fixed message, never the backend's own words."""
