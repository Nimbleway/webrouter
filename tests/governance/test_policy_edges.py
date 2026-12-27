"""Policy edge cases: a domain entry too long for DNS, and an unknown field's name kept out of errors."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from web_router.governance import DomainRule, Policy


def test_an_unknown_field_is_hidden_and_a_known_one_still_named() -> None:
    with pytest.raises(ValidationError) as refused:
        Policy.model_validate({"domains": {"allow": [""], "https://u:pw9@h/": 1}})
    locs = sorted(error["loc"] for error in refused.value.errors())
    assert locs == [("domains", "<unknown field>"), ("domains", "allow", 0)]
    assert "pw9" not in str(refused.value) + refused.value.json() + repr(refused.value.errors())


@pytest.mark.parametrize(
    ("data", "fields"),
    [
        ({"domians": {}}, "data_apis, domains, mode, name, providers, safe_search, url_policy"),
        ({"domains": {"alow": ["example.com"]}}, "allow, block"),  # the rule it sits in, not the policy
    ],
)
def test_an_unknown_field_error_names_the_fields_its_rule_takes(data: dict[str, object], fields: str) -> None:
    with pytest.raises(ValidationError) as refused:
        Policy.model_validate(data)
    assert f"this rule takes {fields}" in str(refused.value)
    assert "domians" not in str(refused.value) and "alow" not in str(refused.value)


def _host(length: int) -> str:
    """A name of ``length`` characters: three 63-letter labels, then one that fills it up, then ``.com``."""
    return ".".join(["a" * 63] * 3 + ["b" * (length - 196)]) + ".com"


@pytest.mark.parametrize("entry", [_host(253), _host(253) + "."])  # the canonical form drops the root dot
def test_a_domain_entry_as_long_as_dns_allows_is_kept(entry: str) -> None:
    assert DomainRule(allow=(entry,)).allow == (_host(253),)


def test_a_domain_entry_longer_than_dns_allows_is_refused() -> None:
    with pytest.raises(ValidationError, match="not a valid hostname"):
        DomainRule(allow=(_host(254),))
