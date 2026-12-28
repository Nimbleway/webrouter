"""A hostname read for URL matching, the URL policy, policy entries and site lists: as a browser does.

The URL Standard maps a non-ASCII name by UTS #46, non-transitional: full-width letters and digits, other
dot characters (``。``) and case are mapped first, then each non-ASCII label is punycode-encoded. So
``faß.de`` is ``xn--fa-hia.de`` (IDNA 2003 would say ``fass.de``), and ``127.0.0.1。`` is ``127.0.0.1``.
Nothing here resolves DNS or falls back to IDNA 2003, and nothing knows public suffixes: ``co.uk`` reads
as a hostname like any other.
"""

from __future__ import annotations

import re
import unicodedata

import idna

_ACE_PREFIX = "xn--"
_LABEL = re.compile(r"[a-z0-9_-]+")
"""Letters, digits, ``-`` and ``_``: the only ASCII a label of a mapped hostname may hold."""
# The URL Standard's forbidden domain code points: a mapped host that holds one is refused.
_FORBIDDEN = frozenset(map(chr, range(0x21))) | frozenset("#/:<>?@[\\]^|%\x7f")
# The bidi classes that make a name a bidi name (RFC 5893). AN, an Arabic digit, is left out: idna's own
# check of each label already refuses a label that holds one but no R or AL letter.
_RIGHT_TO_LEFT = ("R", "AL")


def browser_host(host: str) -> str | None:
    """``host`` as a browser maps it, with one root dot dropped; ``None`` where a browser refuses it."""
    name = browser_name(host)
    return None if name is None else name.removesuffix(".")


def browser_name(host: str) -> str | None:
    """``host`` as a browser sends it, root dot kept; ``None`` where the URL Standard refuses it.

    An ASCII host is only lower-cased. A non-ASCII one is mapped, then refused, as a browser refuses it,
    where it maps to nothing, a label is empty, an ``xn--`` label does not decode, a mapped label starts
    with ``xn--`` or a combining mark, holds a joiner out of context or breaks the bidi rule, or the mapped
    name holds a character no host may (full-width ``U+FF05`` maps to ``%``). An emoji, which IDNA 2008
    itself refuses, passes: browsers open it. A character newer than this Python's Unicode tables is
    refused, so the answer can differ between Python versions.
    """
    if host.isascii():
        return host.lower()
    try:
        labels = idna.uts46_remap(host, std3_rules=False).split(".")
        if "" in labels[:-1] or labels == [""]:  # an empty label or name; a root dot is kept
            return None
        name = ".".join(map(_browser_label, labels))
        _keep_bidi_rule(labels)
    except ValueError:  # idna.IDNAError, and idna's lookup of a character with no name before a joiner
        return None
    return None if _FORBIDDEN.intersection(name) else name


def _browser_label(label: str) -> str:
    if not label.isascii():
        return _unicode_label(label)
    if label.startswith(_ACE_PREFIX):  # it must decode to one non-ASCII label that encodes back to it
        shown = idna.uts46_remap(_unencoded(label), std3_rules=False)
        if shown.isascii() or _unicode_label(shown) != label:
            raise idna.IDNAError(label)
    return label


def _unicode_label(label: str) -> str:
    joiners = (i for i, char in enumerate(label) if char in "\u200c\u200d")
    if label.startswith(_ACE_PREFIX) or not all(idna.valid_contextj(label, i) for i in joiners):
        raise idna.IDNAError(label)
    idna.check_initial_combiner(label)
    idna.check_bidi(label)  # refuses, too, a character newer than this Python's Unicode tables
    return _ACE_PREFIX + label.encode("punycode").decode("ascii")


def canonical_host(entry: str) -> str | None:
    """``entry`` as a hostname a rule can name, in ``xn--`` form; ``None`` where it is none.

    Mapped as :func:`browser_host` maps it, but each label is then held to IDNA 2008: a non-ASCII or
    ``xn--`` label must pass ``idna``'s own checks (joiners, bidi, emoji are refused), and any other label
    holds only letters, digits, ``-`` and ``_``. So an entry no request host could equal is refused, not stored.
    """
    try:
        labels = idna.uts46_remap(entry, std3_rules=False).removesuffix(".").split(".")
        name = ".".join(map(_strict_label, labels))
        _keep_bidi_rule(labels)
    except ValueError:  # idna.IDNAError, and idna's lookup of a character with no name before a joiner
        return None
    return name


def _strict_label(label: str) -> str:
    if label.isascii() and not label.startswith(_ACE_PREFIX):
        if not _LABEL.fullmatch(label):
            raise UnicodeError(label)
        return label
    return idna.alabel(label).decode("ascii")


def _keep_bidi_rule(labels: list[str]) -> None:
    """Raise unless every label keeps the bidi rule, where any label reads right to left: UTS #46 applies
    the rule to the whole name, so a Hebrew label beside ``123`` is refused for the ``123``."""
    shown = [_unencoded(label) for label in labels if label]  # a non-ASCII label after xn-- fails here
    if any(unicodedata.bidirectional(char) in _RIGHT_TO_LEFT for label in shown for char in label):
        for label in shown:
            idna.check_bidi(label, check_ltr=True)


def _unencoded(label: str) -> str:
    return label[len(_ACE_PREFIX) :].encode().decode("punycode") if label.startswith(_ACE_PREFIX) else label


def in_subtree(host: str, domain: str) -> bool:
    """Whether ``host`` is ``domain`` or one of its subdomains: ``docs.example.com`` is under ``example.com``,
    ``badexample.com`` is not. Both are compared as given, so map them the same way first."""
    return host == domain or host.endswith(f".{domain}")
