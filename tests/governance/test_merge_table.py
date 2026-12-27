"""The merge rules as a truth table: two layers of one field, and the field they merge to."""

from __future__ import annotations

from typing import Any

import pytest

from web_router.governance import DataApiRule, DomainRule, Policy, PolicyConflict, ProviderRule
from web_router.governance.merge import tighten

CONFLICT = "conflict"
_ADS, _CRM = DataApiRule(vendor="ads"), DataApiRule(vendor="crm")
_READ = DataApiRule(vendor="ads", endpoints=("read",))
_WRITE = DataApiRule(vendor="ads", endpoints=("list", "read"), allow_writes=True)
_EX, _DOCS, _ORG = "example.com", "docs.example.com", "other.org"


def _allow(*hosts: str) -> DomainRule:
    return DomainRule(allow=hosts)


def _block(*hosts: str) -> DomainRule:
    return DomainRule(block=hosts)


def _use(*names: str) -> ProviderRule:
    return ProviderRule(allow=names)


def _deny(*names: str) -> ProviderRule:
    return ProviderRule(deny=names)


TABLE: list[tuple[str, Any, Any, Any]] = [
    # domains: allow lists meet by subtree, blocks join, a block wins
    ("domains", _allow(_EX), None, _allow(_EX)),
    ("domains", _allow(_EX), _allow(_DOCS), _allow(_DOCS)),
    ("domains", _allow(_EX, _DOCS), None, _allow(_EX)),  # a subdomain of an allowed entry adds nothing
    ("domains", _allow(_EX), _allow(_ORG), CONFLICT),
    ("domains", _block(_DOCS), _block(_ORG), _block(_DOCS, _ORG)),
    ("domains", _block(_DOCS), _block(_EX), _block(_EX)),
    ("domains", _allow(_EX), _block(_DOCS), DomainRule(allow=(_EX,), block=(_DOCS,))),
    ("domains", _allow(_DOCS), _block(_EX), CONFLICT),
    # providers: allow lists keep what both name, denies join, a deny wins
    ("providers", _use("exa", "jina"), _use("jina", "tavily"), _use("jina")),
    ("providers", _use("exa"), _use("tavily"), CONFLICT),
    ("providers", _deny("exa"), _deny("jina"), _deny("exa", "jina")),
    ("providers", _use("exa", "jina"), _deny("exa"), ProviderRule(allow=("jina",), deny=("exa",))),
    ("providers", _use("exa"), _deny("exa"), CONFLICT),
    # safe_search: the strictest level set
    ("safe_search", "off", "strict", "strict"),
    ("safe_search", "moderate", None, "moderate"),
    # url_policy: public_only when either sets it
    ("url_policy", "public_only", None, "public_only"),
    # data_apis: vendors both name, endpoints meet, writes only where both allow them
    ("data_apis", (_ADS, _CRM), (_ADS,), (_ADS,)),
    ("data_apis", (_ADS,), None, (_ADS,)),
    ("data_apis", (_ADS,), (_CRM,), CONFLICT),
    ("data_apis", (_WRITE,), (_READ,), (_READ,)),
    ("data_apis", (_WRITE,), (_ADS,), (DataApiRule(vendor="ads", endpoints=("list", "read")),)),
    ("data_apis", (DataApiRule(vendor="ads", endpoints=("list",)),), (_READ,), CONFLICT),
    ("data_apis", (DataApiRule(vendor="ads", endpoints=("list",)), _CRM), (_READ, _CRM), (_CRM,)),
]


@pytest.mark.parametrize(("field", "left", "right", "merged"), TABLE)
def test_the_truth_table(field: str, left: Any, right: Any, merged: Any) -> None:
    layers = (Policy.model_validate({field: left}), Policy.model_validate({field: right}))
    for pair in (layers, layers[::-1]):
        if merged == CONFLICT:
            with pytest.raises(PolicyConflict):
                tighten(*pair)
        else:
            assert getattr(tighten(*pair), field) == merged
