"""The data-driven router's method table: every method's backends and tiers a benchmark measured.

Each row is one backend at one tier (``nimble.research@medium``): how it runs in web-router (its provider, and the
``effort`` or vendor mode the tier is), its measured quality from 0 to 1, its mean cost per call in US dollars and
its median latency. The router reads each row as a :class:`~.providers.Point` on the same scale as the provider
table's, so :mod:`.lines` ranks them the same way. A release whose method table has no search rows ranks search from
the provider table instead.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from web_router.constants_data_driven import (
    DATA_DRIVEN_CI95,
    DATA_DRIVEN_MANIFEST_FILE,
    DATA_DRIVEN_TIERED,
    MSG_DATA_DRIVEN_METHOD_ROW,
    MSG_DATA_DRIVEN_METHOD_TABLE,
    MSG_DATA_DRIVEN_POINT_ID,
    MSG_DATA_DRIVEN_UNREADABLE,
)
from web_router.exceptions import ConfigurationError
from web_router.routing.contract import ToolName
from web_router.routing.data_driven.providers import Point, is_measure
from web_router.routing.data_driven.table import read_release

METHOD_ENTRY = "method_table"
"""The manifest's entry naming the method table's file."""


@dataclass(frozen=True)
class MethodRow:
    """One measured backend and tier of a method."""

    method: ToolName
    provider: str
    effort: str | None
    """The ``effort`` the tier is called with; ``None`` for a tier that is a vendor mode, or a backend's one tier."""
    mode: str | None
    """The vendor mode the tier is; ``None`` for the backend's default."""
    cost: float
    """The measured mean cost per call, in US dollars."""
    point: Point
    """The row on the provider table's scale: quality points, dollars per thousand calls, median seconds."""

    @property
    def id(self) -> str:
        """The candidate id the row runs as."""
        return f"{self.method}:{self.provider}" + (f":{self.mode}" if self.mode else "")


@dataclass(frozen=True)
class MethodTable:
    """One release's measured rows of every method; empty for a release that ships none."""

    measured: str = ""
    rows: tuple[MethodRow, ...] = ()

    def of(self, method: str) -> list[MethodRow]:
        """The rows that measure ``method``."""
        return [row for row in self.rows if row.method == method]

    @property
    def extra_modes(self) -> dict[str, list[str]]:
        """The vendor modes the rows name, per backend: what the router asks to be shown."""
        asked: dict[str, list[str]] = {}
        for row in self.rows:
            if row.mode:
                asked.setdefault(row.provider, []).append(row.mode)
        return asked

    @property
    def measured_costs(self) -> dict[tuple[str, str, str | None], float]:
        """Each browse row's measured cost by ``(method, backend, mode)``: browse has no list price."""
        return {("browse", row.provider, row.mode): row.cost for row in self.of("browse")}


def _optional(value: object) -> bool:
    return value is None or (isinstance(value, str) and bool(value))


def checked_row(row: Mapping[str, Any]) -> MethodRow:
    """One row as a :class:`MethodRow`, refused unless every field is there and every measure finite."""
    arm, method, provider = row.get("arm"), row.get("method"), row.get("provider")
    measures = [row.get(name) for name in ("quality", "cost", "latency")]
    usable = (
        isinstance(arm, str)
        and method in DATA_DRIVEN_TIERED
        and isinstance(provider, str)
        and bool(provider)
        and _optional(row.get("effort"))
        and _optional(row.get("mode"))
        and all(map(is_measure, measures))
        and float(measures[0]) <= 1  # type: ignore[arg-type]
    )
    if not usable:
        raise ConfigurationError(
            MSG_DATA_DRIVEN_METHOD_TABLE.format(why=MSG_DATA_DRIVEN_METHOD_ROW.format(row=dict(row)))
        )
    quality, cost, latency = (float(number) for number in measures)  # type: ignore[arg-type]
    point = Point(str(arm), quality * 100, DATA_DRIVEN_CI95, cost * 1000, latency)
    return MethodRow(method, str(provider), row.get("effort"), row.get("mode"), cost, point)  # type: ignore[arg-type]


def checked_rows(rows: Iterable[Mapping[str, Any]]) -> tuple[MethodRow, ...]:
    """Every row as a :class:`MethodRow`, an arm named twice refused."""
    checked = tuple(checked_row(row) for row in rows)
    arms = [row.point.id for row in checked]
    if repeated := sorted({arm for arm in arms if arms.count(arm) > 1}):
        raise ConfigurationError(MSG_DATA_DRIVEN_METHOD_TABLE.format(why=MSG_DATA_DRIVEN_POINT_ID.format(ids=repeated)))
    return checked


@lru_cache(maxsize=1)
def shipped_methods() -> MethodTable:
    """The method table of the release this package ships, checked once; empty when the release names none."""
    try:
        named = read_release(DATA_DRIVEN_MANIFEST_FILE).get(METHOD_ENTRY)
        if named is None:
            return MethodTable()
        data = read_release(named["file"], sha256=named["sha256"], message=MSG_DATA_DRIVEN_METHOD_TABLE)
        return MethodTable(str(data["measured"]), checked_rows(data["rows"]))
    except (KeyError, TypeError, AttributeError, ValueError, OSError) as exc:
        why = MSG_DATA_DRIVEN_UNREADABLE.format(error=type(exc).__name__)
        raise ConfigurationError(MSG_DATA_DRIVEN_METHOD_TABLE.format(why=why)) from exc
