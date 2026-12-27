"""Governance policies merged into the one a call obeys: each layer can only tighten what the others allow.

Field by field, over the layers that set the field (a field no layer sets stays ungoverned):

- ``domains``: blocks join; allow lists meet by subtree, so ``docs.example.com`` and ``example.com`` meet
  at ``docs.example.com``, and an allowed domain inside a block is dropped: a block wins.
- ``providers``: denies join; allow lists keep the backends every one names, less any denied.
- ``safe_search``: the strictest level. ``url_policy``: ``public_only`` when any layer sets it.
- ``data_apis``: the vendors every list names; each vendor's endpoint lists meet, and it may write only
  where every rule allows writes. A vendor whose endpoint lists share nothing is left out, so calls to it
  are refused; the field conflicts only when no vendor is left.

When allow lists share nothing, so no call could pass, the merge raises :class:`PolicyConflict`; it
never falls back to a wider list. Merged at startup, that is a configuration error; where a layer is
known only when a call arrives, refuse that call.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from functools import reduce
from typing import Any

from web_router.constants_governance import MSG_NO_COMMON_ENTRY
from web_router.exceptions import ConfigurationError, WebRouterError
from web_router.governance.policy import DataApiRule, DomainRule, Policy, ProviderRule
from web_router.providers._safe_search import LEVELS

Lineage = Callable[[str], tuple[str, ...]]
"""An entry, then every entry that would cover it: a domain's parents, or a name alone. Lookups in a set
keep each merge linear in the entries, however long the lists."""


class PolicyConflict(ConfigurationError, ValueError):
    """One field's allow lists share no entry, so the merged policy could let no call through. Names the
    field and the layers that set it, never an entry."""

    def __init__(self, field: str, layers: tuple[str, ...]) -> None:
        message = MSG_NO_COMMON_ENTRY.format(field=field, layers=", ".join(layers))
        WebRouterError.__init__(self, message)  # no .env hint: a layer name is no variable
        self.field = field
        self.layers = layers


class _NoCommonEntry(Exception):
    """Raised by a field's merge; :func:`tighten` turns it into a :class:`PolicyConflict` naming the field."""


@dataclass(frozen=True)
class HypotheticalFailure:
    """The shadow layers, added to the enforcing ones, would conflict: why, without naming any entry."""

    reason: str


@dataclass(frozen=True)
class EffectivePolicy:
    """What a call obeys (``enforcing``), and what it would obey if the shadow layers enforced too."""

    enforcing: Policy
    hypothetical: Policy | HypotheticalFailure
    layers: tuple[str, ...]
    """The name of each layer merged, in the order given."""


def merge(*policies: Policy) -> EffectivePolicy:
    """``policies`` as one :class:`EffectivePolicy`: the ``enforce`` layers tightened into ``enforcing``, and
    every layer, shadow ones too, into ``hypothetical``. Raises :class:`PolicyConflict` when the enforcing
    layers conflict; shadow layers that would conflict only make ``hypothetical`` a failure."""
    enforcing = tighten(*(policy for policy in policies if policy.mode == "enforce"))
    hypothetical: Policy | HypotheticalFailure
    try:
        hypothetical = tighten(*policies)
    except PolicyConflict as error:
        hypothetical = HypotheticalFailure(str(error))
    return EffectivePolicy(enforcing, hypothetical, tuple(policy.name for policy in policies))


def tighten(*policies: Policy) -> Policy:
    """``policies`` as one enforcing policy that refuses whatever any of them refuses, whatever their mode.
    The order does not matter, and merging a policy with itself gives what merging it alone gives."""
    levels = [LEVELS.index(policy.safe_search) for policy in policies if policy.safe_search is not None]
    return Policy(
        domains=_field(policies, "domains", _domains),
        providers=_field(policies, "providers", _providers),
        safe_search=LEVELS[max(levels)] if levels else None,
        data_apis=_field(policies, "data_apis", _data_apis),
        url_policy="public_only" if any(policy.url_policy for policy in policies) else None,
    )


def _field(policies: Sequence[Policy], field: str, merge_rules: Callable[[list[Any]], Any]) -> Any:
    """``field`` merged over the layers that set it, or ``None`` when none does."""
    layers = [policy for policy in policies if getattr(policy, field) is not None]
    if not layers:
        return None
    try:
        return merge_rules([getattr(policy, field) for policy in layers])
    except _NoCommonEntry:
        raise PolicyConflict(field, tuple(policy.name for policy in layers)) from None


def _domains(rules: Sequence[DomainRule]) -> DomainRule:
    allows = [rule.allow for rule in rules if rule.allow is not None]
    allow, block = _allow_less_block(allows, [host for rule in rules for host in rule.block], _domain_and_parents)
    return DomainRule(allow=allow, block=block)


def _providers(rules: Sequence[ProviderRule]) -> ProviderRule:
    allows = [rule.allow for rule in rules if rule.allow is not None]
    allow, deny = _allow_less_block(allows, [name for rule in rules for name in rule.deny], lambda name: (name,))
    return ProviderRule(allow=allow, deny=deny)


def _allow_less_block(
    allows: Sequence[tuple[str, ...]], blocks: Iterable[str], lineage: Lineage
) -> tuple[tuple[str, ...] | None, tuple[str, ...]]:
    """The allow lists met and the blocks joined, then each allowed entry inside a block dropped."""
    block = _roots(blocks, lineage)
    if not allows:
        return None, block
    met = reduce(lambda left, right: _meet(left, right, lineage), allows[1:], _roots(allows[0], lineage))
    blocked = set(block)
    allow = tuple(entry for entry in met if not _covered(entry, blocked, lineage))
    if not allow:
        raise _NoCommonEntry
    return allow, block


def _meet(left: Sequence[str], right: Sequence[str], lineage: Lineage) -> tuple[str, ...]:
    """What both lists cover: each entry of one that lies inside an entry of the other."""
    lefts, rights = set(left), set(right)
    both = [entry for entry in lefts if _covered(entry, rights, lineage)]
    return _roots(both + [entry for entry in rights if _covered(entry, lefts, lineage)], lineage)


def _roots(entries: Iterable[str], lineage: Lineage) -> tuple[str, ...]:
    """``entries`` sorted, without one another covers: ``docs.example.com`` goes where ``example.com`` is."""
    unique = set(entries)
    return tuple(sorted(e for e in unique if not any(parent in unique for parent in lineage(e)[1:])))


def _covered(entry: str, entries: set[str], lineage: Lineage) -> bool:
    return any(other in entries for other in lineage(entry))


def _domain_and_parents(host: str) -> tuple[str, ...]:
    labels = host.split(".")
    return tuple(".".join(labels[i:]) for i in range(len(labels)))


def _data_apis(lists: Sequence[tuple[DataApiRule, ...]]) -> tuple[DataApiRule, ...]:
    """The vendors every list names, each vendor's rules merged; one pass over the rules, grouped by vendor."""
    by_vendor: dict[str, list[DataApiRule]] = {}
    for rule in (rule for rules in lists for rule in rules):
        by_vendor.setdefault(rule.vendor, []).append(rule)
    merged = [_vendor(rules) for rules in by_vendor.values() if len(rules) == len(lists)]  # Policy names a vendor once
    kept = tuple(sorted((rule for rule in merged if rule is not None), key=lambda rule: rule.vendor))
    if not kept:
        raise _NoCommonEntry
    return kept


def _vendor(rules: Sequence[DataApiRule]) -> DataApiRule | None:
    """One vendor's rules as one, or ``None`` where their endpoint lists share nothing."""
    lists = [set(rule.endpoints) for rule in rules if rule.endpoints is not None]
    endpoints = tuple(sorted(set.intersection(*lists))) if lists else None
    if endpoints == ():
        return None
    writes = all(rule.allow_writes for rule in rules)
    return DataApiRule(vendor=rules[0].vendor, endpoints=endpoints, allow_writes=writes)
