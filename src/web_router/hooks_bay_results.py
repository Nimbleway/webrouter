"""What Bay's results check sends: each item's texts in overlapping pieces, and the items it denied taken out."""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, Any

from web_router.constants_bay import (
    BAY_ALLOW,
    BAY_COUNTS,
    BAY_DENY,
    BAY_FIELD_CHARS,
    BAY_LIST_FIELDS,
    BAY_NO_DECISION,
    BAY_NOT_SENT,
    BAY_OVERLAP_CHARS,
    BAY_PIECE_CHARS,
    BAY_REST_ID,
    BAY_RESULT_TEXT,
    LOG_BAY_REMOVED,
)
from web_router.constants_policy import MSG_POLICY_REMOVED, POLICY_NO_REASON
from web_router.exceptions_policy import PolicyError
from web_router.hooks import no_decision
from web_router.hooks_bay_http import ask, denied

if TYPE_CHECKING:
    from web_router.hooks_bay import BayHook

_LOG = logging.getLogger(__name__)


async def checked_data(bay: BayHook, product: str, request_id: str, data: dict[str, Any]) -> dict[str, Any] | None:
    """``data`` without the items Bay denied, or ``None`` when it denied none.

    Raises:
        PolicyError: when Bay denies anything outside the items: an answer, a report, a citation.
    """
    lists = {key: data[key] for key in BAY_LIST_FIELDS if isinstance(data.get(key), list)}
    checked = {f"{key}.{i}": item for key, items in lists.items() for i, item in enumerate(items)}
    checked[BAY_REST_ID] = {key: value for key, value in data.items() if key not in (*lists, *BAY_NOT_SENT)}
    sent = [(item_id, entry) for item_id, item in checked.items() for entry in _entries(item_id, item)]
    answer = await ask(bay, "results", product, request_id, {"results": [entry for _, entry in sent]}) if sent else []
    if not answer:
        return None
    verdicts: dict[str, Any] = {}
    for verdict in (verdict for verdict in answer if isinstance(verdict, dict)):
        if (item_id := str(verdict.get("id"))) not in verdicts or _weight(verdict) >= _weight(verdicts[item_id]):
            verdicts[item_id] = verdict  # the strongest verdict for an item stands, whatever Bay says of it after
    refused: dict[str, Any] = {}
    for item_id, entry in sorted(sent, key=lambda pair: pair[0] != BAY_REST_ID):  # the rest first: its deny wins
        if (found := verdicts.get(entry["id"])) is not None and denied(bay, found):
            if item_id == BAY_REST_ID:
                raise PolicyError(found.get("reason"))
            refused[item_id] = found
    if any(entry["id"] not in verdicts for _, entry in sent):
        no_decision(bay, BAY_NO_DECISION)  # once for every item Bay left undecided
    return _without(data, lists, refused) if refused else None


def _weight(verdict: dict[str, Any]) -> int:
    """How much a verdict counts against its item: a decided deny most, then no decision, then an allow."""
    if verdict.get("failOpenReason") is not None or verdict.get("decision") not in (BAY_ALLOW, BAY_DENY):
        return 1
    return 2 if verdict.get("decision") == BAY_DENY else 0


def _without(data: dict[str, Any], lists: dict[str, list[Any]], refused: dict[str, Any]) -> dict[str, Any]:
    """``data`` less its ``refused`` items, each logged; a refused page is one more of an extract's failures."""
    kept = dict(data)
    for key, items in lists.items():
        kept[key] = [item for i, item in enumerate(items) if f"{key}.{i}" not in refused]
        if isinstance(count := data.get(BAY_COUNTS.get(key, "")), int):
            kept[BAY_COUNTS[key]] = count - len(items) + len(kept[key])
    for item_id, verdict in refused.items():
        reason = verdict.get("reason") or POLICY_NO_REASON
        _LOG.warning(LOG_BAY_REMOVED, item_id, reason)
        key, _, index = item_id.partition(".")
        if key == "documents" and isinstance(page := lists[key][int(index)], dict):
            failure = {"url": page.get("url", ""), "error": MSG_POLICY_REMOVED.format(reason=reason)}
            kept["failures"] = [*(kept.get("failures") or []), {**failure, "kind": PolicyError.kind}]
    return kept


def _entries(item_id: str, item: Any) -> list[dict[str, str]]:
    """``item`` as the results Bay reads: its texts, with every other field as JSON after its content.

    A long content goes as several overlapping pieces, so nothing can hide past a limit or across a cut. Each piece
    repeats the other texts, so a long one of those goes with the content.
    """
    fields = item if isinstance(item, dict) else {"content": item}
    texts = {
        name: text
        for name in BAY_RESULT_TEXT
        if isinstance(text := fields.get(name), str) and text and (name == "content" or len(text) <= BAY_FIELD_CHARS)
    }
    others = {key: value for key, value in fields.items() if key not in texts and value}
    content = texts.pop("content", "")
    if others:
        content += "\n" + json.dumps(others, ensure_ascii=False, default=str)
    if not texts and not content:
        return []
    starts = range(0, max(1, len(content) - BAY_OVERLAP_CHARS), BAY_PIECE_CHARS - BAY_OVERLAP_CHARS)
    pieces = [content[at : at + BAY_PIECE_CHARS] for at in starts]
    return [{"id": f"{item_id}.{n}" if n else item_id, **texts, "content": piece} for n, piece in enumerate(pieces)]
