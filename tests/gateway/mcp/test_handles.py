"""The MCP handle store: per-key, tagged per process, and bounded in records and in raw payload bytes."""

from __future__ import annotations

from web_router_gateway.mcp.handles import KeyHandles

PAYLOAD = {"text": "x" * 90}  # 104 bytes as JSON


def test_two_processes_never_give_out_the_same_handle() -> None:
    """A replica, or the same one after a restart, starts its count again: only its tag tells its handles apart."""
    one, other = KeyHandles(), KeyHandles()
    handle = one.add("a", "search", PAYLOAD).handle
    assert other.add("a", "search", PAYLOAD).handle != handle and other.get("a", handle) is None


def test_each_key_numbers_its_own_handles_and_reads_only_them() -> None:
    handles = KeyHandles()
    for _ in range(3):
        handles.add("a", "search", PAYLOAD)
    mine = handles.add("b", "search", PAYLOAD)
    assert mine.handle.endswith("0001") and handles.get("a", mine.handle) is not mine
    assert handles.get("b", mine.handle) is mine


def test_past_the_record_cap_the_oldest_result_is_dropped() -> None:
    handles = KeyHandles(records=2)
    first, *_ = (handles.add(kid, "search", PAYLOAD) for kid in ("a", "b", "c"))
    assert handles.get("a", first.handle) is None and handles.get("c", "search-" + handles.tag + "0001")


def test_past_the_byte_cap_the_oldest_payloads_go_until_the_rest_fit() -> None:
    handles = KeyHandles(raw_bytes=250)
    kept = [handles.add("a", "extract", PAYLOAD) for _ in range(3)]
    assert [handles.get("a", one.handle) is not None for one in kept] == [False, True, True]


def test_a_payload_past_the_one_payload_cap_keeps_its_handle_but_not_its_payload() -> None:
    handles = KeyHandles(one_raw=100)
    record = handles.add("a", "extract", PAYLOAD)
    assert handles.get("a", record.handle) is record and record.raw is None
    assert handles.add("a", "extract", {"small": 1}).raw == {"small": 1}


def test_the_store_keeps_counts_for_no_more_keys_than_records() -> None:
    """Keys that come and go leave no count behind once their results are gone, and a key seen again starts over."""
    handles = KeyHandles(records=2)
    for kid in ("a", "b", "c"):
        handles.add(kid, "search", PAYLOAD)
    assert len(handles._issued) == 2 and handles.add("a", "search", PAYLOAD).handle.endswith("0001")
