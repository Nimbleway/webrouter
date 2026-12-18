# Fake web provider

A deterministic, offline stand-in for web vendors, for tests that need to know
exactly which backend was called, with which credential, in what order, and
what it billed. It plugs into the library through its normal provider
registry, so the real router, fallback chain, error classification and job
polling all run unchanged. It opens no sockets and stores no keys.

## What it gives you

- **Six methods.** `search`, `extract`, `answer`, `live_data`, and the jobs
  `research` and `browse`.
- **A ledger.** `vendor.ledger.calls` lists every call in order as a `Call`:
  `seq`, `provider`, `method`, credential `alias`, `attempt_id`, `subject`
  (query, URLs, source or job id), `fate` and `charge_usd`.
  `vendor.ledger.rows()` gives `(provider, method, alias, fate, charge_usd)`
  tuples for short assertions, and `vendor.ledger.charged(provider=None)` gives
  the total billed.
- **Scripted steps.** Each `(provider, method)` has a queue of steps, played
  in order. A call with nothing queued is `Step.ok()`. Check
  `vendor.pending()` to confirm every scripted step was played.

| Step | Vendor accepts? | Charges? | The caller sees |
|---|---|---|---|
| `Step.ok(charge_usd)` | yes | yes | an answer, `request_id` = the attempt id |
| `Step.fail(status)` | no | no | `ProviderError` with `status_code` and `kind` from that status |
| `Step.disconnect()` | no | no | `ProviderError`: server disconnected without a response |
| `Step.lost(charge_usd)` | yes | yes | the same disconnect error: the answer was lost after the work was done |

Every step also takes `delay_s`. A sync call sleeps for it, and an async call
awaits it, so concurrent async calls overlap. Only `disconnect` and `lost`
differ on the books, which is how a test tells an ambiguous acceptance from a
clean failure.

## Credentials

Give the vendor a map from each made-up key to an alias. The ledger books the
alias, never the key. A call with no key is booked as `keyless`, and a call
with a key the vendor does not know is booked as `unknown`.

```python
vendor = FakeVendor({"test-key-a": "acct-a", "test-key-b": "acct-b"})
```

## Plugging it in

`vendor.installed(*names, methods=None)` registers a provider for each name
and method (all six by default) as a custom backend, and removes them when the
block ends. It refuses a name that is already a custom backend for one of the
methods, so leaving the block never removes someone else's registration.
Answers report the scripted charge as `cost_usd` with `cost_source="reported"`.

```python
from tests.fixtures.fake_provider import FakeVendor, Step
from web_router import WebRouter

vendor = FakeVendor({"test-key-a": "acct-a", "test-key-b": "acct-b"})
vendor.script("vendor-a", "search", Step.fail(503))
vendor.script("vendor-b", "search", Step.ok(0.005))

with vendor.installed("vendor-a", "vendor-b"):
    router = WebRouter(
        provider_config={
            "auto": {"chain": ["vendor-a", "vendor-b"]},
            "vendor-a": {"api_key": "test-key-a"},
            "vendor-b": {"api_key": "test-key-b"},
        },
        use_environment=False,
    )
    router.search("who won")

assert vendor.ledger.rows() == [
    ("vendor-a", "search", "acct-a", "fail", 0.0),
    ("vendor-b", "search", "acct-b", "ok", 0.005),
]
```

Pass `use_environment=False` so no real key in the environment can reach a
call.

## Jobs

Research and browse are booked as `research.submit`, `research.poll` and
`research.cancel` (and the same for `browse`), and each can be scripted on its
own. The submission's step also sets how the job runs:

- `Step.ok(charge_usd, polls=2)` reports `running` for two polls, then
  completes.
- `Step.ok(job_fails="detail")` ends the job `failed` with that detail.
- `Step.lost(charge_usd, polls=n)` starts and charges the job, but the caller
  never receives its id.

`vendor.jobs[attempt_id]` holds every job the vendor accepted, including one
whose submission response was lost. It records the job's provider, alias,
`polled` count and whether it was `cancelled`. The job id is the submission's
attempt id.

The library waits between polls. To skip that wait in tests, monkeypatch
`web_router.providers.base.Job.poll_interval` to `0.0`, as this folder's
`conftest.py` does.

## Live data

The catalogue holds one source, `SOURCE` (`fake_pdp`), and honors `offset`
and `limit`. Describing any other name fails with a 404. The provider runs any
source name it is given. Catalogue reads are free and are not booked.

## Examples

- `test_examples.py`: a fallback, and a response lost after the vendor charged
  for it. Both assert the exact ledger, no network attempt and no key in the
  ledger or the response.
- `test_controls.py` and `test_jobs.py`: each control on its own.

The `offline` fixture in `conftest.py` makes any socket connect or DNS lookup
fail the test. Copy it, or the whole `conftest.py`, into a suite that builds on
this fake.
