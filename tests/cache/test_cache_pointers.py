"""One entry per vendor, and the pointer to the newest: whose response a pinned call and an auto one get."""

from __future__ import annotations

from tests.cache._stores import cache_of, response

Q = {"query": "nvidia q3 earnings"}


def test_a_pinned_call_never_gets_another_vendors_response() -> None:
    cache, _ = cache_of(per_vendor=True)
    cache.store(cache.lookup("search", Q), response("brave"), "brave")

    assert not cache.lookup("search", Q, vendor="exa").hit
    assert cache.lookup("search", Q, vendor="brave").hit


def test_a_pinned_miss_does_not_replace_what_auto_reads_and_auto_gets_the_newest() -> None:
    cache, clock = cache_of(per_vendor=True)
    cache.store(cache.lookup("search", Q), response("brave"), "brave")
    clock.now += 10
    cache.store(cache.lookup("search", Q, vendor="exa"), response("exa"), "exa")

    auto = cache.lookup("search", Q)
    brave = cache.lookup("search", Q, vendor="brave")

    assert auto.entry is not None and auto.entry.vendor == "exa"
    assert brave.entry is not None and brave.entry.vendor == "brave"


def test_without_per_vendor_entries_a_pinned_call_takes_any_vendors_response() -> None:
    cache, _ = cache_of()
    cache.store(cache.lookup("search", Q), response("brave"), "brave")

    assert cache.lookup("search", Q, vendor="exa").hit


def test_a_stale_pointer_costs_one_read_not_two() -> None:
    cache, clock = cache_of(per_vendor=True)
    cache.store(cache.lookup("search", Q), response("brave"), "brave")
    clock.now += 100
    reads: list[list[str]] = []
    get_many = cache.cache_store.get_many
    cache.cache_store.get_many = lambda keys: reads.append(keys) or get_many(keys)  # type: ignore[method-assign]

    cache.lookup("search", Q, max_age=50)

    assert len(reads) == 1
