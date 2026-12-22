"""Keep keys, credentials and URLs out of metric labels.

Two layers: a metric may not declare a label whose name could only carry such a thing
(:data:`FORBIDDEN_LABELS`), and every value is scrubbed as it is recorded. A value that looks like a
Gateway key, a URL, an email address or a long random token becomes ``redacted``, whole; anything else
is cut to :data:`LABEL_MAX_CHARS`. Labels come only from the Gateway's own code (a phase, a dependency, a
failure reason), so a real one never trips these rules; the scrub is a backstop, and a short secret such as
a password is not recognised by its shape.
"""

from __future__ import annotations

import re

from web_router_gateway.observability.constants import (
    FORBIDDEN_LABEL_PARTS,
    FORBIDDEN_LABELS,
    LABEL_MAX_CHARS,
    REDACTED,
)

# A Gateway key (wrk_/wra_), with or without its checksum, anywhere in the value, even after an underscore.
_GATEWAY_KEY = re.compile(r"(?<![A-Za-z0-9])wr[ka]_[a-z2-7]{8,}")
# Anything with a scheme or a userinfo part: a URL, a DSN, a credentialed host.
_URL = re.compile(r"[a-z][a-z0-9+.-]*://|\S+@\S+", re.IGNORECASE)
# Vendor keys and bearer tokens: a run of 16 or more letters and digits holding a digit, or a known
# secret prefix. Snake-case words such as ``budget_store_unavailable`` match neither.
_TOKEN = re.compile(
    r"(?<![A-Za-z0-9])(?=[A-Za-z]*\d)[A-Za-z0-9]{16,}"
    r"|\b(?:sk|pk|rk|xox[abp]|ghp|gho|AKIA)[-_A-Za-z0-9]{8,}"
)


def scrub(value: object) -> str:
    """The label value to export for ``value``."""
    text = str(value)
    if _GATEWAY_KEY.search(text) or _URL.search(text) or _TOKEN.search(text):
        return REDACTED
    return text[:LABEL_MAX_CHARS]


def forbidden(label: str) -> bool:
    """Whether a label name could carry a secret, a key id, a URL or a payload."""
    return label in FORBIDDEN_LABELS or any(part in label for part in FORBIDDEN_LABEL_PARTS)
