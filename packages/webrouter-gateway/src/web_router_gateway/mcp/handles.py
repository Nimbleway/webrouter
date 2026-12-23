"""Result handles for the Gateway's MCP tools, each readable only by the key whose call returned it.

Handles live in this process only: they do not outlive a restart, and another replica does not hold them. Each
process tags its handles at random, so a handle from another replica, or from before a restart, never names a
result here. The store is bounded in records and in the bytes of the raw payloads it keeps, the oldest dropped first.
"""

from __future__ import annotations

import json
import secrets
from collections import OrderedDict
from typing import Any

from web_router.constants import MCP_HANDLE_TEMPLATE
from web_router.mcp.shaping import Record
from web_router_gateway.mcp.constants import MAX_RAW_BYTES, MAX_RECORDS, MAX_STORED_RAW_BYTES


class KeyHandles:
    """Every key's handles in one store, least recently added dropped first past ``records`` or ``raw_bytes``."""

    def __init__(
        self, records: int = MAX_RECORDS, raw_bytes: int = MAX_STORED_RAW_BYTES, one_raw: int = MAX_RAW_BYTES
    ) -> None:
        self.records, self.raw_bytes, self.one_raw = records, raw_bytes, one_raw
        self.tag = f"{secrets.token_hex(8)}-"
        self._issued: OrderedDict[str, int] = OrderedDict()
        self._kept: OrderedDict[tuple[str, str], tuple[Record, int]] = OrderedDict()
        self._bytes = 0

    def add(self, kid: str, tool: str, raw: Any) -> Record:
        """Keep ``raw`` under a new handle for ``kid``; a payload past ``one_raw`` bytes is not kept."""
        number = self._issued.pop(kid, 0) + 1  # numbered per key: no key learns another's count
        self._issued[kid] = number
        if len(self._issued) > self.records:  # a key this far back has had all its records dropped already
            self._issued.popitem(last=False)
        size = len(json.dumps(raw, default=str)) if raw is not None else 0
        if size > self.one_raw:
            raw, size = None, 0
        record = Record(handle=MCP_HANDLE_TEMPLATE.format(tool=tool, tag=self.tag, number=number), tool=tool, raw=raw)
        self._kept[(kid, record.handle)] = (record, size)
        self._bytes += size
        while len(self._kept) > self.records or self._bytes > self.raw_bytes:
            _, (_, dropped) = self._kept.popitem(last=False)
            self._bytes -= dropped
        return record

    def get(self, kid: str, handle: str) -> Record | None:
        """``kid``'s record under ``handle``, or ``None``: never another key's, and never one already dropped."""
        kept = self._kept.get((kid, handle))
        return kept[0] if kept is not None else None
