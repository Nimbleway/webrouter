"""The slim REST proxy, accepted end to end: an owner, capped data keys, paid calls, spend, revocation and a restart.

Each test fails the milestone on what it names: a key reaching another key's requests or spend, a call charged twice
(by the vendor or in the Gateway's own spend records), a key that works after it is revoked, spend that does not
match what the vendor billed, a key used from outside its client ranges, a secret written to the database, or the
library failing on its own.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import MetaData

from tests.fixtures.fake_provider import FakeVendor
from tests.gateway.api.conftest import SET
from tests.gateway.isolation.accounts import async_router, keys
from tests.gateway.smoke.conftest import BODIES, CHARGE_USD, CONFIG, CONFIG_DOC, Deployment
from web_router_gateway.auth import parse
from web_router_gateway.config import GatewayConfig

CAP_USD = "0.0035"  # room for three calls' first-attempt holds, not a fourth
CHARGE_MICROS = round(CHARGE_USD * 1_000_000)
RETRY = {"Idempotency-Key": "smoke-retry-1"}
PROXY, INSIDE, OUTSIDE = "10.0.0.5", "203.0.113.7", "198.51.100.1"


async def _key(gateway: Deployment, owner: str, name: str, *cidrs: str) -> str:
    body = {"name": name, "budgets": [{"period": "day", "limit_usd": CAP_USD}], "allowed_cidrs": list(cidrs)}
    async with gateway.admin(owner) as admin:
        created = await admin.post("/admin/v1/keys", json=body)
    assert created.status_code == 201, created.text
    return str(created.json()["key"])


async def _usage(gateway: Deployment, owner: str, name: str) -> dict[str, Any]:
    async with gateway.admin(owner) as admin:
        response = await admin.get(f"/admin/v1/keys/{name}/usage")
    assert response.status_code == 200, response.text
    return dict(response.json())


def _spend(gateway: Deployment) -> list[tuple[str, str, int]]:
    """Every charge the Gateway recorded, as ``(request id, key id, micros)``, read from SQLite."""
    query = "SELECT request_id, key_id, amount_micros FROM spend_events WHERE kind = 'settle' ORDER BY occurred_at_ms"
    with gateway.store.engine.connect() as connection:
        return [(str(r[0]), str(r[1]), int(r[2])) for r in connection.exec_driver_sql(query)]


async def test_a_capped_key_calls_every_method_until_its_cap_and_spend_matches_the_vendor(
    gateway: Deployment, owner: str, vendor: FakeVendor
) -> None:
    token = await _key(gateway, owner, "alice")
    async with gateway.data(token) as data:
        for method, body in BODIES.items():
            response = await data.post(f"/v1/{method}", json=body)
            assert response.status_code == 200, (method, response.text)
        over = await data.post("/v1/search", json=BODIES["search"])
    assert over.status_code == 402 and over.json()["error"]["code"] == "budget_exceeded"
    assert [call.method for call in vendor.ledger.calls] == list(BODIES)
    billed = round(vendor.ledger.charged() * 1_000_000)
    spent = [micros for _, _, micros in _spend(gateway)]
    budget = (await _usage(gateway, owner, "alice"))["budgets"][0]
    assert billed == len(BODIES) * CHARGE_MICROS == sum(spent) == budget["spent_micros"]
    assert budget["reserved_micros"] == 0


async def test_a_retry_after_a_restart_is_not_charged_again_and_a_revoked_key_stays_out(
    gateway: Deployment, owner: str, vendor: FakeVendor
) -> None:
    token = await _key(gateway, owner, "alice")
    async with gateway.data(token) as data:
        first = await data.post("/v1/search", json=BODIES["search"], headers=RETRY)
    assert first.status_code == 200
    gateway.restart()
    async with gateway.data(token) as data:
        again = await data.post("/v1/search", json=BODIES["search"], headers=RETRY)
    assert again.status_code == 409 and again.json()["error"]["code"] == "already_completed"
    assert len(vendor.ledger.calls) == 1 and [m for _, _, m in _spend(gateway)] == [CHARGE_MICROS]
    async with gateway.admin(owner) as admin:
        assert (await admin.post("/admin/v1/keys/alice/disable")).status_code == 200
    for restart in (False, True):
        if restart:
            gateway.restart()
        async with gateway.data(token) as data:
            refused = await data.post("/v1/search", json=BODIES["search"])
        assert refused.status_code == 401, refused.text
    assert len(vendor.ledger.calls) == 1


async def test_one_key_never_reaches_another_keys_requests_spend_or_listener(
    gateway: Deployment, owner: str, vendor: FakeVendor
) -> None:
    alice, bob = await _key(gateway, owner, "alice"), await _key(gateway, owner, "bob")
    async with gateway.data(alice) as data:
        done = await data.post("/v1/search", json=BODIES["search"], headers=RETRY)
    status_url = f"/v1/requests/{done.headers['x-webrouter-request-id']}"
    async with gateway.data(bob) as data:
        assert (await data.get(status_url)).status_code == 404
    async with gateway.data(alice) as data:
        assert (await data.get(status_url)).status_code == 200
    usage = {name: await _usage(gateway, owner, name) for name in ("alice", "bob")}
    assert [kid for _, kid, _ in _spend(gateway)] == [usage["alice"]["kid"]]
    assert [u["budgets"][0]["spent_micros"] for u in usage.values()] == [CHARGE_MICROS, 0]
    async with gateway.admin(alice) as admin:
        assert (await admin.get("/admin/v1/keys/alice/usage")).status_code == 401
    async with gateway.data(owner) as data:
        assert (await data.post("/v1/search", json=BODIES["search"])).status_code == 401
    assert len(vendor.ledger.calls) == 1


def _stored_text(gateway: Deployment) -> str:
    """Every value in every table of the store, as text, on SQLite or PostgreSQL alike."""
    tables = MetaData()
    tables.reflect(gateway.store.engine)
    with gateway.store.engine.connect() as connection:
        rows = [row for table in tables.sorted_tables for row in connection.execute(table.select())]
    return "\n".join(str(value) for row in rows for value in row)


async def test_no_secret_reaches_the_database_or_an_answer(gateway: Deployment, owner: str) -> None:
    token = await _key(gateway, owner, "alice")
    async with gateway.data(token) as data:
        answered = await data.post("/v1/answer", json=BODIES["answer"])
    assert answered.status_code == 200
    stored = _stored_text(gateway)
    assert "alice" in stored  # the right store: the key's name is there, its secret is not
    parsed = [key.secret for key in map(parse, (owner, token)) if key is not None]
    secrets = [owner, token, *parsed, *keys(SET, 1).values()]
    assert len(parsed) == 2
    assert not [secret for secret in secrets if secret in stored or secret in answered.text]


async def test_a_key_answers_only_from_inside_its_client_ranges(gateway: Deployment, owner: str) -> None:
    token = await _key(gateway, owner, "carol", "203.0.113.0/24")
    client_ip = {"mode": "forwarded", "trusted_proxies": [PROXY]}
    forwarded = GatewayConfig.model_validate({**CONFIG_DOC, "server": {"client_ip": client_ip}})
    for config, peer, header in ((CONFIG, INSIDE, None), (forwarded, PROXY, INSIDE)):
        async with gateway.data(token, config=config, peer=peer) as data:
            inside = await data.post("/v1/search", json=BODIES["search"], headers=_xff(header))
        assert inside.status_code == 200, inside.text
    for config, peer, header in ((CONFIG, OUTSIDE, None), (forwarded, PROXY, OUTSIDE), (forwarded, OUTSIDE, INSIDE)):
        async with gateway.data(token, config=config, peer=peer) as data:
            outside = await data.post("/v1/search", json=BODIES["search"], headers=_xff(header))
        assert outside.status_code == 403, (config.server.client_ip.mode, peer, header)


def _xff(header: str | None) -> dict[str, str]:
    return {"X-Forwarded-For": header} if header else {}


async def test_the_library_answers_on_its_own_with_no_gateway(vendor: FakeVendor) -> None:
    router = async_router(keys(SET, 1))
    try:
        result = await router.search(BODIES["search"]["query"])
    finally:
        await router.aclose()
    assert result.results and [call.alias for call in vendor.ledger.calls] == [SET]
