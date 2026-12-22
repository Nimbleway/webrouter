"""The governance policy model: what it refuses when built, how it normalises, and its JSON form and digest. Offline."""

from __future__ import annotations

import subprocess
import sys

import pytest
from pydantic import ValidationError

from web_router.governance import DataApiRule, DomainRule, Policy, ProviderRule

_FULL = {
    "name": "acme",
    "mode": "shadow",
    "domains": {"allow": ["docs.example.com"], "block": ["reddit.com"]},
    "safe_search": "strict",
    "providers": {"deny": ["keirolabs"]},
    "data_apis": [{"vendor": "github", "endpoints": ["github.repo"], "allow_writes": False}],
    "url_policy": "public_only",
}


def test_domain_entries_take_one_canonical_form() -> None:
    rule = DomainRule(
        allow=("*.Example.COM.", "example.com", "faß.de", "\uff25\uff38\uff21\uff2d\uff30\uff2c\uff25\uff0eorg"),
        block=("b.com", "a.com"),
    )
    assert rule.allow == ("example.com", "example.org", "xn--fa-hia.de")
    assert rule.block == ("a.com", "b.com")


@pytest.mark.parametrize(
    ("entry", "why"),
    [
        ("93.184.216.34", "IP address"),
        ("[::1]", "IP address"),
        ("127.1", "IP address"),
        ("0x7f.1", "IP address"),
        ("example.com/blog", "not a bare hostname"),
        ("https://example.com", "not a bare hostname"),
        ("example.com:443", "not a bare hostname"),
        ("user@example.com", "not a bare hostname"),
        ("exa mple.com", "not a bare hostname"),
        ("sub%2etrusted.com", "not a bare hostname"),
        ("com", "bare suffix"),
        ("*.com", "bare suffix"),
        ("a..b", "not a valid hostname"),
        ("*.*.example.com", "not a valid hostname"),
        ("a.*.com", "not a valid hostname"),
        ("*example.com", "not a valid hostname"),
        ("a<b.com", "not a valid hostname"),
        ("a|b.com", "not a valid hostname"),
        ("a^b.com", "not a valid hostname"),
        ("a\x00b.com", "not a valid hostname"),
        ("a\x7fb.com", "not a valid hostname"),
        ("  ", "cannot be empty"),
    ],
)
def test_a_domain_entry_that_is_no_hostname_is_refused(entry: str, why: str) -> None:
    for field in ("allow", "block"):
        with pytest.raises(ValidationError, match=why):
            DomainRule.model_validate({field: [entry]})


@pytest.mark.parametrize(
    ("build", "value"),
    [
        (lambda: DomainRule(block=("https://user:placeholder-pass@example.com",)), "placeholder-pass"),
        (lambda: DomainRule(block=("placeholder-host.example.com/path",)), "placeholder-host"),
        (lambda: DomainRule(allow=("placeholdersuffix",)), "placeholdersuffix"),
        (lambda: DomainRule(allow=("placeholder..example",)), "placeholder"),
        (lambda: DomainRule(block=("192.0.2.77",)), "192.0.2.77"),
        (lambda: Policy(mode="placeholder-mode"), "placeholder-mode"),  # type: ignore[arg-type]
        (lambda: Policy(data_apis=(DataApiRule(vendor="placeholder-v"),) * 2), "placeholder-v"),
        (lambda: Policy.from_json('{"placeholder_key": 1, "placeholder_key": 2}'), "placeholder_key"),
        (lambda: Policy.model_validate({"domains": {"allow": ["u:placeholder-pw@a.com"]}}), "placeholder-pw"),
        (lambda: Policy.model_validate_json('{"name": "placeholder-json"'), "placeholder-json"),
    ],
)
def test_a_refusal_names_the_field_and_reason_but_never_the_rejected_value(build: object, value: str) -> None:
    with pytest.raises(ValueError) as refused:
        build()  # type: ignore[operator]
    error = refused.value
    shown = [str(error), repr(error.errors()), error.json()] if isinstance(error, ValidationError) else [str(error)]
    assert not [text for text in shown if value in text]


@pytest.mark.parametrize(
    "build",
    [
        lambda: DomainRule(allow=()),
        lambda: ProviderRule(allow=()),
        lambda: DataApiRule(vendor="github", endpoints=()),
    ],
)
def test_an_empty_allow_list_is_refused(build: object) -> None:
    with pytest.raises(ValidationError, match="allow list cannot be empty"):
        build()  # type: ignore[operator]


def test_no_allow_list_is_none_and_an_empty_block_list_is_fine() -> None:
    assert DomainRule().allow is None
    assert ProviderRule(deny=()).deny == ()


def test_provider_and_vendor_ids_are_lower_cased_sorted_and_deduplicated() -> None:
    assert ProviderRule(allow=("Tavily", "EXA", "exa")).allow == ("exa", "tavily")
    assert DataApiRule(vendor=" GitHub ").vendor == "github"
    with pytest.raises(ValidationError, match="cannot be empty"):
        ProviderRule(deny=("",))


def test_data_api_rules_sort_by_vendor_and_refuse_a_vendor_twice() -> None:
    policy = Policy(data_apis=(DataApiRule(vendor="z"), DataApiRule(vendor="a", endpoints=("a.one",))))
    assert [rule.vendor for rule in policy.data_apis or ()] == ["a", "z"]
    with pytest.raises(ValidationError, match="more than once"):
        Policy(data_apis=(DataApiRule(vendor="a"), DataApiRule(vendor="A", allow_writes=True)))


@pytest.mark.parametrize(
    "data",
    [
        {"safe_serch": "strict"},
        {"domains": {"alow": ["example.com"]}},
        {"providers": {"deny": [], "block": ["exa"]}},
        {"data_apis": [{"vendor": "github", "writes": True}]},
        {"mode": "audit"},
        {"safe_search": "high"},
        {"url_policy": "private_ok"},
        {"name": " "},
        {"providers": {"deny": "exa"}},
        {"data_apis": [{"vendor": "github", "allow_writes": "yes"}]},
    ],
)
def test_an_unknown_field_or_value_is_refused(data: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        Policy.model_validate(data)


def test_a_built_policy_cannot_be_changed() -> None:
    policy = Policy.model_validate(_FULL)
    with pytest.raises(ValidationError, match="frozen"):
        policy.name = "other"
    with pytest.raises(ValidationError, match="frozen"):
        policy.domains.block = ()  # type: ignore[union-attr]
    assert isinstance(policy.domains.block, tuple)  # type: ignore[union-attr]


def test_a_policy_file_with_a_repeated_key_is_refused() -> None:
    with pytest.raises(ValueError, match="repeats a key"):
        Policy.from_json('{"safe_search": "strict", "safe_search": "off"}')
    with pytest.raises(ValueError, match="repeats a key"):
        Policy.from_json('{"domains": {"block": ["a.com"], "block": []}}')


def test_a_policy_file_loads_as_the_same_policy() -> None:
    text = Policy.model_validate(_FULL).model_dump_json()
    assert Policy.from_json(text) == Policy.model_validate(_FULL)


def test_a_policy_survives_a_json_round_trip_unchanged() -> None:
    policy = Policy.model_validate(_FULL)
    again = Policy.model_validate_json(policy.model_dump_json())
    assert again == policy
    assert again.digest() == policy.digest()
    assert again.model_dump_json() == policy.model_dump_json()


def test_policies_that_mean_the_same_share_a_digest() -> None:
    one = Policy(domains=DomainRule(block=("B.com", "a.com", "a.com.")), mode="enforce")
    two = Policy(domains=DomainRule(block=("a.com", "b.com")))
    assert one.digest() == two.digest()
    assert Policy().digest() == Policy(name="policy", safe_search=None).digest()


@pytest.mark.parametrize(
    "change",
    [
        {"name": "other"},
        {"mode": "enforce"},
        {"safe_search": "moderate"},
        {"providers": {"deny": ["exa"]}},
        {"domains": {"allow": ["docs.example.com"], "block": ["quora.com"]}},
        {"data_apis": [{"vendor": "github", "endpoints": ["github.repo"], "allow_writes": True}]},
        {"url_policy": None},
    ],
)
def test_any_change_changes_the_digest(change: dict[str, object]) -> None:
    assert Policy.model_validate({**_FULL, **change}).digest() != Policy.model_validate(_FULL).digest()


def test_the_digest_is_the_same_in_another_process() -> None:
    policy = Policy.model_validate(_FULL)
    script = (
        "import sys; from web_router.governance import Policy; "
        "print(Policy.model_validate_json(sys.stdin.read()).digest())"
    )
    run = subprocess.run(
        [sys.executable, "-c", script], input=policy.model_dump_json(), capture_output=True, text=True, check=True
    )
    assert run.stdout.strip() == policy.digest()


def test_the_digest_of_a_fixed_policy_is_pinned() -> None:
    """A change to the canonical form changes every stored digest; it must be deliberate."""
    assert Policy.model_validate(_FULL).digest() == "2efe37a43eb8243edc0495ec8b5617324b7239db56bdb1dc5084ffdcde793e7f"
