"""Bay's transport: one check posted, sent again in halves on a 413, and the verdicts read back."""

from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING, Any

from web_router.constants_bay import (
    BAY_ALLOW,
    BAY_DENY,
    BAY_NO_ANSWER,
    BAY_NO_DECISION,
    BAY_REASONS,
    BAY_STOP_STATUSES,
    BAY_TOO_BIG,
    BAY_TOO_BIG_REASON,
    MSG_BAY_REFUSED,
)
from web_router.constants_remote import REMOTE_WHY_NOT_JSON
from web_router.exceptions_policy import PolicyConfigurationError, PolicyError
from web_router.hooks import no_decision
from web_router.routing.decider_http import post_json
from web_router.routing.remote_errors import RemoteRouterError
from web_router.vendors.masking import mask

if TYPE_CHECKING:
    from web_router.hooks_bay import BayHook


async def ask(bay: BayHook, check: str, product: str, request_id: str, sent: dict[str, Any]) -> list[Any]:
    """Bay's verdict on each result sent, a whole allow counting for each; a deny of the whole check raises.

    Raises:
        PolicyError: when Bay denies the whole check.
        PolicyUnavailableError: when Bay decides nothing in time, unless ``bay.fail_open``.
        PolicyConfigurationError: when Bay refuses the key or the URL.
    """
    head = {"check": check, "requestId": request_id, "product": product, "caller": bay.caller}
    got: list[Any] = []
    try:
        # One deadline for the check, resends included; never the call's time left, so a late page is still checked.
        async with asyncio.timeout(bay.target.timeout_s):
            await _post(bay, head, sent, got)
    except TimeoutError:
        no_decision(bay, BAY_NO_ANSWER)  # failing open, the verdicts already received still count
    return got


async def _post(bay: BayHook, head: dict[str, Any], sent: dict[str, Any], got: list[Any]) -> None:
    """:func:`ask`'s POST, its verdicts added to ``got``; sent again in halves on a 413, blocked if it cannot halve."""
    # Half a surrogate pair, NaN, or an object JSON cannot hold must not fail the call or skip its check.
    text = json.dumps({**head, **sent}, ensure_ascii=False, default=str).encode(errors="replace")
    body = json.loads(text, parse_constant=str)
    try:
        answer = await post_json(bay.target, body, bay.target.timeout_s)
    except RemoteRouterError as exc:
        if exc.status in BAY_STOP_STATUSES:
            raise PolicyConfigurationError(MSG_BAY_REFUSED.format(status=exc.status)) from None
        if exc.status != BAY_TOO_BIG:
            no_decision(bay, exc.why)
            return
        results = sent.get("results", [])
        if not (middle := len(results) // 2):
            raise PolicyError(BAY_TOO_BIG_REASON) from None  # padding a call must not skip its check
        await _halves(bay, head, (results[:middle], results[middle:]), got)
        return
    if not isinstance(answer, dict):
        answer = {"failOpenReason": REMOTE_WHY_NOT_JSON}
    found = answer.get("results")
    found = found if isinstance(found, list) else []
    _mask_reasons([answer, *found], bay.key)
    denials = [item for item in found if isinstance(item, dict) and item.get("decision") == BAY_DENY]
    if denials and "results" not in sent:  # a query's item deny holds, with a failOpenReason or without
        raise PolicyError(denials[0].get("reason"))
    if found and answer.get("failOpenReason") is None and answer.get("decision") != BAY_DENY:
        got.extend(found)
    elif denied(bay, answer):
        raise PolicyError(answer.get("reason"))
    else:  # a whole allow decides each result it was sent, so a 413 half answered whole still counts
        refused = {item.get("id"): item.get("reason") for item in denials}
        got.extend(_verdict(entry.get("id"), refused) for entry in sent.get("results", []))


async def _halves(bay: BayHook, head: dict[str, Any], parts: tuple[list[Any], ...], got: list[Any]) -> None:
    """Each part posted at once: a deny in one stops the other and is raised over any other part's failure."""
    halves = [asyncio.create_task(_post(bay, head, {"results": part}, got)) for part in parts]
    failed: Exception | None = None
    try:
        for half in asyncio.as_completed(halves):
            try:
                await half
            except PolicyError:
                raise  # the finally below stops the other half
            except Exception as exc:  # the other half may still deny; a setup error is never hidden by no answer
                failed = exc if failed is None or isinstance(exc, PolicyConfigurationError) else failed
    finally:
        for half in halves:
            half.cancel()
    if failed is not None:
        raise failed


def _verdict(item: Any, refused: dict[Any, Any]) -> dict[str, Any]:
    """An item's verdict when Bay decided none as a whole: an item Bay named as denied stays denied, with its reason."""
    if item in refused:
        return {"id": item, "decision": BAY_DENY, "reason": refused[item]}
    return {"id": item, "decision": BAY_ALLOW}


def _mask_reasons(verdicts: list[Any], key: str) -> None:
    """Mask ``key`` in each verdict's reasons, which reach logs, errors and the model; nothing else is touched."""
    keys = [key, json.dumps(key)[1:-1]]  # as written, and as JSON escaped it
    for verdict in verdicts:
        for name in BAY_REASONS:
            if isinstance(verdict, dict) and (text := verdict.get(name)):
                verdict[name] = mask(text if isinstance(text, str) else json.dumps(text, default=str), keys)


def denied(bay: BayHook, verdict: dict[str, Any]) -> bool:
    """Whether Bay denied, which holds with or without a ``failOpenReason``; anything else undecided is
    :func:`.no_decision`."""
    why, decision = verdict.get("failOpenReason"), verdict.get("decision")
    if decision == BAY_DENY:
        return True
    if why is not None or decision != BAY_ALLOW:  # an empty reason is still no decision
        no_decision(bay, why or BAY_NO_DECISION)
    return False
