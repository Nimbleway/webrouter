"""A governance policy as typed data: which domains, providers and Data API endpoints a call may reach.

A policy is checked once, when it is built: every model is frozen and refuses unknown fields, and every
list is normalised to a sorted, deduplicated tuple, so two policies that mean the same thing compare equal
and share one :meth:`Policy.digest`. Nothing here enforces a policy.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Annotated, Any, Literal, Self

from pydantic import AfterValidator, BaseModel, ConfigDict, StrictBool, ValidationError, model_validator
from pydantic_core import PydanticCustomError

from web_router._hostnames import canonical_host
from web_router._hosts import host_address
from web_router.constants_governance import (
    HOST_PUNCTUATION,
    MAX_HOST_LENGTH,
    MSG_DUPLICATE_KEY,
    MSG_DUPLICATE_VENDOR,
    MSG_EMPTY_ALLOW,
    MSG_EMPTY_ENTRY,
    MSG_HOST_INVALID,
    MSG_HOST_IP,
    MSG_HOST_PATH,
    MSG_HOST_SUFFIX,
    MSG_NOT_JSON,
    WILDCARD,
)
from web_router.routing.url_policy import UrlPolicy
from web_router.types_options import SafeSearch

_NUMERIC_LABEL = re.compile(r"0x[0-9a-f]*|[0-9]+")
"""A last label a browser reads as a number, so the whole name as an IPv4 address (``127.1``, ``0x7f.1``)."""
_UNKNOWN_FIELD = "<unknown field>"


def _entry(value: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError(MSG_EMPTY_ENTRY)
    return value


def _host(entry: str) -> str:
    """``entry`` as one canonical hostname (:func:`~web_router._hostnames.canonical_host`), no ``*.`` prefix."""
    entry = _entry(entry)
    if host_address(entry.strip("[]")) is not None:
        raise ValueError(MSG_HOST_IP)
    if HOST_PUNCTUATION & set(entry) or any(char.isspace() for char in entry):
        raise ValueError(MSG_HOST_PATH)
    host = canonical_host(entry.removeprefix(WILDCARD))
    if host is None or len(host) > MAX_HOST_LENGTH:  # ``<``, a joiner, a name DNS cannot hold: matches no site
        raise ValueError(MSG_HOST_INVALID)
    if _NUMERIC_LABEL.fullmatch(host.rpartition(".")[2]):
        raise ValueError(MSG_HOST_IP)
    if "." not in host:
        raise ValueError(MSG_HOST_SUFFIX)
    return host


def _unique(values: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(sorted(set(values)))


def _allow(values: tuple[str, ...] | None) -> tuple[str, ...] | None:
    """An allow list, where ``None`` means no list and an empty one would allow nothing at all."""
    if values is None:
        return None
    if not values:
        raise ValueError(MSG_EMPTY_ALLOW)
    return _unique(values)


def _loc(error: Any) -> tuple[int | str, ...]:
    """Where ``error`` sits, with an unknown field's name, which the caller wrote and may hold a credential, hidden."""
    loc: tuple[int | str, ...] = error["loc"]
    return (*loc[:-1], _UNKNOWN_FIELD) if error["type"] == "extra_forbidden" else loc


def _redacted(error: ValidationError) -> ValidationError:
    """``error`` with each rejected input dropped, which may be a URL with a credential: only paths and reasons."""
    lines = [{"type": PydanticCustomError(e["type"], e["msg"]), "loc": _loc(e), "input": None} for e in error.errors()]
    return ValidationError.from_exception_data(error.title, lines, hide_input=True)  # type: ignore[arg-type]


class _Strict(BaseModel):
    """Frozen and refusing unknown fields; no error shows a rejected input, in its text, ``errors()`` or ``json()``."""

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    @model_validator(mode="wrap")
    @classmethod
    def _redact(cls, data: Any, handler: Any) -> Any:
        try:
            return handler(data)
        except ValidationError as error:
            raise _redacted(error) from None

    @classmethod
    def model_validate_json(cls, json_data: str | bytes | bytearray, **kwargs: Any) -> Self:
        """As pydantic's, but a file that is not JSON at all is refused without keeping the file, even as a cause."""
        try:
            return super().model_validate_json(json_data, **kwargs)
        except ValidationError as error:
            redacted = _redacted(error)
        raise redacted

    def __setattr__(self, name: str, value: Any) -> None:
        try:
            return super().__setattr__(name, value)
        except ValidationError as error:
            redacted = _redacted(error)
        raise redacted


Host = Annotated[str, AfterValidator(_host)]
Name = Annotated[str, AfterValidator(lambda value: _entry(value).lower())]
"""A provider or vendor id, which the router reads in any case."""
Entry = Annotated[str, AfterValidator(_entry)]


class DomainRule(_Strict):
    """Which hostnames a call may reach; each entry covers its subdomains."""

    allow: Annotated[tuple[Host, ...] | None, AfterValidator(_allow)] = None
    block: Annotated[tuple[Host, ...], AfterValidator(_unique)] = ()


class ProviderRule(_Strict):
    """Which backends, by registry id, a call may use."""

    allow: Annotated[tuple[Name, ...] | None, AfterValidator(_allow)] = None
    deny: Annotated[tuple[Name, ...], AfterValidator(_unique)] = ()


class DataApiRule(_Strict):
    """What a call may send to one Data API vendor: its catalog endpoints (``None`` for all), and whether writes."""

    vendor: Name
    endpoints: Annotated[tuple[Entry, ...] | None, AfterValidator(_allow)] = None
    allow_writes: StrictBool = False


def _by_vendor(rules: tuple[DataApiRule, ...] | None) -> tuple[DataApiRule, ...] | None:
    """``rules`` sorted by vendor; a vendor named twice is refused rather than one rule silently winning."""
    if rules is None:
        return None
    if not rules:
        raise ValueError(MSG_EMPTY_ALLOW)
    if len({rule.vendor for rule in rules}) < len(rules):
        raise ValueError(MSG_DUPLICATE_VENDOR)
    return tuple(sorted(rules, key=lambda rule: rule.vendor))


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    data = dict(pairs)
    if len(data) < len(pairs):
        raise ValueError(MSG_DUPLICATE_KEY)
    return data


def _empty_as_none(rule: Any) -> Any:
    """A rule that sets no constraint is stored as ``None``, which means the same and shares its digest."""
    return None if rule == type(rule)() else rule


class Policy(_Strict):
    """One governance policy. A field left ``None`` is not governed; ``mode="shadow"`` records without refusing."""

    name: Entry = "policy"
    mode: Literal["enforce", "shadow"] = "enforce"
    domains: Annotated[DomainRule | None, AfterValidator(_empty_as_none)] = None
    safe_search: SafeSearch | None = None
    providers: Annotated[ProviderRule | None, AfterValidator(_empty_as_none)] = None
    data_apis: Annotated[tuple[DataApiRule, ...] | None, AfterValidator(_by_vendor)] = None
    url_policy: UrlPolicy | None = None

    @classmethod
    def from_json(cls, text: str | bytes) -> Policy:
        """The policy in a JSON file's ``text``, refusing a key the file repeats where plain JSON keeps the last.
        A file that does not parse is refused with an error that keeps none of the file, not even as its cause."""
        try:
            data = json.loads(text, object_pairs_hook=_no_duplicates)
        except (ValueError, RecursionError) as error:
            reason = MSG_DUPLICATE_KEY if error.args == (MSG_DUPLICATE_KEY,) else MSG_NOT_JSON
        else:
            return cls.model_validate(data)
        raise ValueError(reason)

    def digest(self) -> str:
        """SHA-256 of the canonical JSON form, the same in every process; fields at their default are left out,
        so a field added later keeps the digests of policies that do not set it."""
        data = self.model_dump(mode="json", exclude_defaults=True)
        canonical = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        return hashlib.sha256(canonical.encode("ascii")).hexdigest()
