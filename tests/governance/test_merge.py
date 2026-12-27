"""Merging policies: tighten-only, by subtree, with shadow layers kept apart from what a call obeys."""

from __future__ import annotations

from collections.abc import Callable
from itertools import product

import pytest

from web_router._hostnames import in_subtree
from web_router.constants_dotenv import MSG_ENVIRONMENT_UNREAD_PREFIX
from web_router.exceptions import ConfigurationError
from web_router.governance import (
    DataApiRule,
    DomainRule,
    HypotheticalFailure,
    Policy,
    PolicyConflict,
    ProviderRule,
    merge,
)
from web_router.governance.merge import tighten

_HOSTS = ("example.com", "docs.example.com", "api.example.com", "other.org", "a.other.org", "badexample.com")
_PROVIDERS = ("exa", "jina", "tavily")
_CALLS = tuple(product(("ads", "crm"), ("list", "read"), (False, True)))
_LEVELS = ("off", "moderate", "strict")

_SAMPLES = (
    Policy(),
    Policy(domains=DomainRule(allow=("example.com",))),
    Policy(domains=DomainRule(allow=("docs.example.com", "other.org"), block=("a.other.org",))),
    Policy(domains=DomainRule(block=("api.example.com",)), safe_search="moderate"),
    Policy(domains=DomainRule(allow=("other.org",))),
    Policy(providers=ProviderRule(allow=("exa", "tavily"))),
    Policy(providers=ProviderRule(deny=("tavily",)), safe_search="strict", url_policy="public_only"),
    Policy(
        data_apis=(DataApiRule(vendor="ads", endpoints=("list", "read"), allow_writes=True), DataApiRule(vendor="crm"))
    ),
    Policy(data_apis=(DataApiRule(vendor="ads", endpoints=("read",)),), safe_search="off"),
)
_CONFLICT = "conflict"
_SPACE = {"host": len(_HOSTS), "provider": len(_PROVIDERS), "api": len(_CALLS)}


def _outcome(build: Callable[[], Policy]) -> Policy | str:
    try:
        return build()
    except PolicyConflict:
        return _CONFLICT


def _refused(policy: Policy) -> set[tuple[object, ...]]:
    """Every call in the sample space ``policy`` refuses."""
    refused: set[tuple[object, ...]] = set()
    if (rule := policy.domains) is not None:
        for host in _HOSTS:
            allowed = rule.allow is None or any(in_subtree(host, domain) for domain in rule.allow)
            if not allowed or any(in_subtree(host, domain) for domain in rule.block):
                refused.add(("host", host))
    if (providers := policy.providers) is not None:
        refused |= {("provider", name) for name in _PROVIDERS if name in providers.deny}
        refused |= {("provider", name) for name in _PROVIDERS if providers.allow and name not in providers.allow}
    if policy.safe_search is not None:
        refused |= {("level", level) for level in _LEVELS[: _LEVELS.index(policy.safe_search)]}
    if policy.url_policy:
        refused.add(("private",))
    if policy.data_apis is not None:
        rules = {rule.vendor: rule for rule in policy.data_apis}
        for vendor, endpoint, write in _CALLS:
            api = rules.get(vendor)
            if api is None or (api.endpoints and endpoint not in api.endpoints) or (write and not api.allow_writes):
                refused.add(("api", vendor, endpoint, write))
    return refused


def test_a_merge_refuses_exactly_what_some_layer_refuses() -> None:
    for left, right in product(_SAMPLES, repeat=2):
        merged = _outcome(lambda: tighten(left, right))  # noqa: B023 -- called at once
        both = _refused(left) | _refused(right)
        if merged == _CONFLICT:  # a conflict is right only when one field already refuses all its calls
            assert any(sum(call[0] == kind for call in both) == size for kind, size in _SPACE.items())
        else:
            assert isinstance(merged, Policy)
            assert _refused(merged) == both


def test_merging_is_associative_and_the_order_does_not_matter() -> None:
    for a, b, c in product(_SAMPLES, repeat=3):
        flat = _outcome(lambda: tighten(a, b, c))  # noqa: B023 -- called at once
        assert _outcome(lambda: tighten(tighten(a, b), c)) == flat  # noqa: B023
        assert _outcome(lambda: tighten(a, tighten(b, c))) == flat  # noqa: B023
        assert _outcome(lambda: tighten(c, a, b)) == flat  # noqa: B023


@pytest.mark.parametrize("policy", _SAMPLES)
def test_merging_is_idempotent(policy: Policy) -> None:
    assert tighten(policy, policy) == tighten(policy) == tighten(tighten(policy))


def _layer(*hosts: str, block: tuple[str, ...] = ()) -> Policy:
    return Policy(domains=DomainRule(allow=hosts or None, block=block))


_GITHUB, _SLACK = DataApiRule(vendor="github"), DataApiRule(vendor="slack")


@pytest.mark.parametrize(
    ("layers", "field"),
    [
        ((_layer("example.com"), _layer("badexample.com")), "domains"),  # a lookalike is no subdomain
        ((Policy(providers=ProviderRule(allow=("exa",))), Policy(providers=ProviderRule(deny=("exa",)))), "providers"),
        ((Policy(data_apis=(_GITHUB,)), Policy(data_apis=(_SLACK,))), "data_apis"),
    ],
)
def test_allow_lists_that_share_nothing_conflict_rather_than_widen(layers: tuple[Policy, ...], field: str) -> None:
    with pytest.raises(PolicyConflict) as refused:
        tighten(*layers)
    assert refused.value.field == field


def test_a_conflict_names_the_field_and_the_layers_that_set_it_but_no_entry() -> None:
    org, key = _layer("example.com").model_copy(update={"name": "org"}), _layer("badexample.com")
    with pytest.raises(PolicyConflict) as refused:
        tighten(org, Policy(name="other", safe_search="strict"), key)
    assert (refused.value.field, refused.value.layers) == ("domains", ("org", "policy"))
    assert isinstance(refused.value, ConfigurationError) and isinstance(refused.value, ValueError)
    message = str(refused.value)
    assert "domains" in message and "org, policy" in message and "example.com" not in message


def test_a_layer_named_like_a_variable_gets_no_environment_hint(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("web_router._dotenv.reads_environment", lambda: False)  # where the hint would be added
    with pytest.raises(PolicyConflict) as refused:
        tighten(_layer("example.com").model_copy(update={"name": "ORG_POLICY"}), _layer("other.org"))
    assert "ORG_POLICY" in str(refused.value) and MSG_ENVIRONMENT_UNREAD_PREFIX not in str(refused.value)


_ORG = _layer("example.com")
_KEY = _layer("docs.example.com")


@pytest.mark.parametrize(
    ("org_mode", "key_mode", "enforced"),
    [("enforce", "shadow", ("example.com",)), ("shadow", "enforce", ("docs.example.com",))],
)
def test_a_shadow_layer_changes_only_the_hypothetical_policy_in_either_nesting(
    org_mode: str, key_mode: str, enforced: tuple[str, ...]
) -> None:
    org, key = _ORG.model_copy(update={"mode": org_mode}), _KEY.model_copy(update={"mode": key_mode})
    for layers in ((org, key), (key, org)):
        effective = merge(*layers)
        assert effective.enforcing.domains == DomainRule(allow=enforced)
        assert effective.hypothetical == tighten(org, key) == tighten(_KEY)
        assert effective.layers == tuple(layer.name for layer in layers)


def test_a_shadow_layer_that_would_conflict_never_breaks_enforcement() -> None:
    effective = merge(_ORG, _layer("other.org").model_copy(update={"mode": "shadow"}))
    assert effective.enforcing == tighten(_ORG)
    assert isinstance(effective.hypothetical, HypotheticalFailure)
    reason = effective.hypothetical.reason
    assert "domains" in reason and "policy, policy" in reason and "other.org" not in reason


def test_enforcing_layers_that_conflict_fail_the_merge_whatever_the_shadow_layers_say() -> None:
    with pytest.raises(PolicyConflict):
        merge(_ORG, _layer("other.org"), Policy(mode="shadow"))
