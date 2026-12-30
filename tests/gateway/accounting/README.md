# Gateway budget accounting invariants

Invariant tests for how the WebRouter Gateway holds, settles and recovers
money, run against SQLite (WAL) and PostgreSQL. They call the Gateway's own
budget store (`web_router_gateway.budgets`) on a database migrated to the
Gateway's schema; the helpers here only adapt the calls and read the ledger
back with raw SQL. Nothing in `src/` imports them.

## The model

- **Money** is integer micro-dollars (`BIGINT`). Estimates round up, settlements
  round to the nearest micro-dollar.
- **Budget window**: one row per budget and period, holding `limit`, `spent`,
  `reserved` and `overage`. It is created on first use, so no reset job runs.
- **Reservation**: one hold of a fixed amount over one or more windows (a day and
  a month, a key and its team), with a state (`held`, `settled`, `released`), a
  lease (`expires_at`), and `assumed` and `verified` flags for orphan recovery.
  Tables: `budget_windows`, `budget_reservations` and
  `budget_reservation_windows`; amounts are the `*_micros` columns.
- **Reserve** (`budgets/reserve.py`): one transaction locks every window, in ascending
  id order on PostgreSQL (`SELECT ... FOR UPDATE`) or under SQLite's
  `BEGIN IMMEDIATE` write lock. It commits only if `spent + reserved + amount <=
  limit` holds in every hard window. Refusals are classified: when `spent +
  amount > limit` in any hard window, the result is `402 budget_exceeded`, which
  takes precedence. Otherwise held funds are in the way and the result is
  `429 budget_temporarily_reserved`. Soft windows never block.
- **Grow** (`budgets/reserve.py`): a hold still held is raised to a higher amount, room checked for the
  difference. It locks the hold row first (`SELECT ... FOR UPDATE`), then its windows: the order settle,
  release and recovery take them in, so a growing hold never deadlocks with them.
- **Settle** (`budgets/settle.py`): one guarded `UPDATE ... WHERE state = 'held'`.
  Only the transaction that changes the state moves money, so a repeat does
  nothing. Actual cost goes into the windows the hold was taken in, even after a
  new period has started. Anything above the hold is added to `overage`, and the
  same transaction hands the posting to a spend sink. Here the sink is the
  Gateway's event store (`web_router_gateway.storage.events`), which writes a
  spend event and an outbox row.
- **Orphan recovery**: a hold whose lease ended more than 60 seconds ago is
  charged at its estimate and marked `assumed`, never released, because expiry
  cannot prove the money unspent. A later vendor-confirmed charge is posted once,
  as a difference, into the original windows.

`audit.py` reads the ledger back and checks, for every window:
`spent + reserved <= limit + overage` (hard windows); `reserved` equals the open
holds; `spent` equals the posted events; `overage` equals the charges above
holds. Across the ledger, each spend event has exactly one outbox row.

## What the tests prove

| Claim | Test |
|---|---|
| 200 contenders with room for 50: exactly 50 start, 150 get 429 | `test_admission.py` |
| A permanent shortfall returns 402 even while holds are outstanding | `test_admission.py` |
| A duplicate settle does nothing, also when 20 settles of one hold race | `test_settlement.py` |
| Two above-hold charges accumulate explicit overage | `test_settlement.py` |
| A crash at any point of reserve or settle leaves the ledger untouched, and the retry posts once | `test_faults.py` |
| A connection killed mid-transaction rolls back and frees its locks | `test_faults.py` |
| A hold that grows while it is settled, released or recovered neither deadlocks nor moves money twice | `../budgets/test_grow_races.py` |
| Orphans are charged once, even with racing recoverers; a verified difference posts once | `test_orphans.py` |
| Random walks and concurrent churn over shared windows keep every invariant | `test_interleavings.py` |

Without the `FOR UPDATE` row lock, the 200-contender test admits all 200 on
PostgreSQL. That test is what catches a missing lock.

## Running the PostgreSQL half

Every test runs once per store. The PostgreSQL run uses, in order:

1. `WEBROUTER_TEST_POSTGRES_URL=postgresql://user:password@host:port/db`, a server
   you provide. Each test creates its own database and drops it afterwards. The
   200-contender test opens about 210 connections, so set `max_connections`
   above that.
2. A throwaway `postgres:16-alpine` container, when `WEBROUTER_TEST_POSTGRES=docker`
   is set or when `CI` is set (GitHub's Linux runners). Once a container is asked
   for, missing Docker or a container that fails to start fails the run instead
   of skipping. The storage tests share the same server
   (`tests/gateway/postgres.py`).
3. Otherwise the PostgreSQL tests skip and name the variable to set.

```bash
WEBROUTER_TEST_POSTGRES=docker uv run pytest tests/gateway/accounting
WEBROUTER_TEST_POSTGRES=docker uv run python -m tests.gateway.accounting.bench
```

`bench.py` measures reserve-and-settle pairs per second, with p50, p95 and p99,
on one shared window at 1, 4 and 16 connections. It asserts nothing.

## Threat notes

What an attacker, a bug or an outage could try, and what stops it here:

- **Spending the same funds twice through concurrency.** Many agents on one key
  race the same window. The check and the hold happen under one lock in one
  transaction, so no second caller can see funds already held. Locks are taken
  in a stable order, and settlement updates windows in that same order, so
  overlapping holds cannot deadlock each other.
- **Settling twice.** A retried settle, a duplicate webhook or two recoverers
  racing are all stopped by the guarded state change. `UNIQUE (reservation_id,
  kind)` on spend events is a second guard at the database level.
- **Crashing mid-transaction.** A process killed between the lock and the commit
  leaves nothing behind, since the database rolls back and releases the locks.
  The caller retries with the same reservation id. A replayed id holds nothing new
  and comes back as `REPLAYED`, not `ADMITTED`, so the call is never dispatched a
  second time.
- **Freeing money by waiting.** Letting a lease expire does not release the hold:
  recovery charges the estimate and marks it assumed. Releasing a hold is only
  for work known never to have reached a vendor.
- **Charges above the estimate.** A vendor can bill more than the hold. The
  excess is recorded as overage instead of being hidden or refused after the
  fact, so `spent` can pass `limit` only by the recorded overage. Later
  admission sees the full spend and returns 402.
- **Negative or fractional money.** Amounts are integers. `CHECK` constraints
  keep `spent`, `reserved` and `overage` non-negative and every hold positive,
  and a negative charge is refused before the ledger is touched.
- **Starving a team with holds.** A large hold can block others with 429 until it
  settles. This is by design: 429 is retryable, and 402 is kept for windows that
  are actually spent.

Out of scope for this prototype: per-call caps, vendor account caps,
authorization of who may see amounts, the store-down `503` path, and prepaid
per-replica allocations for very hot shared windows.

## Measured on one laptop

Reserve plus settle, with event and outbox writes and no provider time, on one
shared window. The client is one Python process.

| Store | 1 connection | 4 connections | 16 connections |
|---|---|---|---|
| SQLite WAL | 3,483 pairs/s, p99 3.9 ms | 4,395 pairs/s, p99 0.6 ms | 3,200 pairs/s, p99 0.6 ms |
| PostgreSQL 16, native | 689 pairs/s, p99 3.4 ms | 964 pairs/s, p99 8.3 ms | 759 pairs/s, p99 124 ms |

PostgreSQL in a Docker Desktop container on the same laptop reached only about
180 pairs/s, because each commit's fsync crosses the VM. One shared PostgreSQL
window meets 500 pairs/s with p99 under 10 ms at 4 connections. At 16, waiting
for the row lock dominates.
