# Gateway hold benchmark: whole-chain vs per-attempt holds

A gateway that enforces a spend window has to hold money before it calls a
backend, because the real cost is only known afterwards. This benchmark compares
two ways to hold it, on the budget ledger prototype in `tests/gateway/accounting/`
and the fake vendor in `tests/fixtures/fake_provider/`. It makes no network or paid
calls. [The load test](#gateway-load-test) below measures the Gateway itself.

- **Whole-chain hold.** One hold per call, for the sum of every backend's list
  price in the fallback chain, settled once when the chain ends.
- **Per-attempt hold.** One hold before each backend attempt, for that backend's
  price. It is settled or released as soon as the attempt ends, and a refused
  hold stops the chain.

## Method

A trace is a fixed list of calls. Each call is a list of attempts down a
three-backend chain that stops at the first answer. Each attempt is fated to
`ok` (80%), `fail` with a 503 (10%), `disconnect` before the vendor accepts the
work (5%) or `lost` after it does (5%), with a scripted latency. The same trace
is replayed through `WebRouter` with both strategies, on SQLite (WAL) and on
PostgreSQL, so both strategies see the same fates, prices and delays.

The gateway charges an attempt for what it can tell from the response. An
answer costs its reported cost, an HTTP error costs nothing, and a dropped
connection costs the full estimate, because the vendor may have billed it.

| Profile | List price | Actual cost of an answer |
|---|---|---|
| `accurate` | $0.005 | 80–100% of the price |
| `pessimistic` | $0.50 | 2% of the price ($0.01) |

The window's limit is 1.25× what the trace owes, so a run that never refuses
wrongly ends at 80% utilization. The default matrix is 200 calls per trace,
0 and 20 ms latency, and 1, 8 and 32 workers. Each worker has its own
connection and router, and all workers start together.

### Metrics

- `refused_429` / `refused_402`: refusals by status. 402 means spent money alone
  leaves no room. 429 means the room is taken by holds still open.
- `false_refusals`: refused calls whose remaining attempts would still have fit,
  checked against what the window finally spent (`spent + unrun <= limit`).
- `utilization`: final spend divided by the limit, capped at 80% by the setup.
- `lock_wait_ms`: time spent in the statement that takes the lock. On SQLite
  that is `BEGIN IMMEDIATE` on every write transaction, settles and releases
  included. On PostgreSQL it is only the `SELECT ... FOR UPDATE` in a
  reservation. A settle or release that waits on the window row there is
  counted in `sql_ms`, not here. Compare this column between strategies, not
  between stores.
- `sql_ms`: time from the start of a successful transaction to its commit.
- `holds`, `holds_released`, `attempts`: ledger rows written and vendor calls made.
- `left_reserved` and `audit_problems`: zero and empty in every row. Each run
  is audited.

## Run it

```bash
uv run python -m benchmarks.gateway.run --out /tmp/holds
WEBROUTER_TEST_POSTGRES_URL=postgresql://... uv run python -m benchmarks.gateway.run --out /tmp/holds
```

Without a PostgreSQL URL, only SQLite runs. `WEBROUTER_TEST_POSTGRES=docker`
starts a container instead. The tests in `tests/gateway/benchmark/` cover the
same paths on small hand-made traces.

## Results

Raw rows are in [`results/seed-0`](results/seed-0) and
[`results/seed-1`](results/seed-1), one run of each seed, from a laptop with
SQLite and a local PostgreSQL 16. Each cell shows whole-chain / per-attempt.
Where two numbers are joined, they are the seed 0 run and the seed 1 run. The
`accurate` profile gives 0 false refusals and 80% utilization on every row, for
both strategies, so the table shows the pessimistic profile only.
Every row in `results/`, the repeats included, was measured on the test ledger
that came before the Gateway's own budget ledger, up to commit 73c50f22; the
benchmark now runs on the Gateway's ledger and has not been rerun since.

| Store | Latency | Workers | False refusals (of 200) | Utilization % | Lock wait p99 ms |
|---|---|---:|---|---|---|
| SQLite | 0 ms | 8 | 0,0 / 0,0 | 80 / 80 | 67–41 / 75–60 |
| SQLite | 0 ms | 32 | 0,24 / 0,0 | 80–71 / 80 | 396–361 / 354–191 |
| SQLite | 20 ms | 8 | 16,22 / 0,0 | 66–68 / 80 | 40–13 / 78–46 |
| SQLite | 20 ms | 32 | 105,127 / 10,25 | 44–26 / 79–73 | 253–62 / 211–114 |
| PostgreSQL | 0 ms | 8 | 21,9 / 0,0 | 71–74 / 80 | 217–27 / 73–22 |
| PostgreSQL | 0 ms | 32 | 57,89 / 0,5 | 41–54 / 80–77 | 283–206 / 442–262 |
| PostgreSQL | 20 ms | 8 | 27,27 / 0,0 | 73–65 / 80 | 104–11 / 158–11 |
| PostgreSQL | 20 ms | 32 | 127,145 / 8,17 | 35–20 / 77–74 | 144–31 / 470–87 |

With one worker, neither strategy refuses anything. Every false refusal in the
table is a 429, not a 402. Per-attempt holds write about 1.2 holds per call
instead of 1 (243 holds vs 200 for the 0 ms trace).

### How much one seed varies

The seed fixes a run's inputs: each call's fallback chain, every attempt's
fate, list price, actual cost and latency. It does not fix execution timing.
With more than one worker, which holds are open at the same moment depends on
how threads are scheduled, so refusals, utilization and timings change from run
to run of the same seed. To show that spread, seed 0 was run three more times
on the same machine; those rows are in
[`results/repeats/seed-0`](results/repeats/seed-0). False refusals (of 200)
across the four seed-0 runs, the committed run first:

| Store | Latency | Workers | Whole-chain | Per-attempt |
|---|---|---:|---|---|
| SQLite | 0 ms | 8 | 0, 0, 0, 0 | 0, 0, 0, 0 |
| SQLite | 0 ms | 32 | 0, 0, 0, 0 | 0, 0, 0, 0 |
| SQLite | 20 ms | 8 | 16, 22, 16, 17 | 0, 0, 0, 0 |
| SQLite | 20 ms | 32 | 105, 117, 108, 95 | 10, 0, 0, 16 |
| PostgreSQL | 0 ms | 8 | 21, 15, 24, 20 | 0, 0, 0, 0 |
| PostgreSQL | 0 ms | 32 | 57, 88, 86, 78 | 0, 21, 0, 0 |
| PostgreSQL | 20 ms | 8 | 27, 19, 14, 35 | 0, 0, 0, 0 |
| PostgreSQL | 20 ms | 32 | 127, 145, 143, 146 | 8, 39, 33, 22 |

Some things do not move. With one worker every count is the same in every run,
and so is the $10 window below. In every cell of all five runs (four of seed 0,
one of seed 1), whole-chain holds refused at least as many calls as per-attempt
holds, and the `accurate` profile gave 0 false refusals and 80% use. Lock waits,
SQL time and throughput move most: lock-wait p99 differs by up to 25× between
runs of the same cell. That is more than the gap between the strategies, so on
this hardware they show no winner on latency.

### The $10 window

Twenty $0.50 holds fill a $10 window. Forty agents each take a hold together,
the admitted twenty run, and the refused twenty retry once the first twenty
have settled.

| Actual cost | First wave | Retry wave |
|---|---|---|
| $0.01 | 20 answered, 20 × 429 (all false), $0.20 spent | 19 answered, 1 × 429 (false), $0.39 spent |
| $0.50 | 20 answered, 20 × 429 (none false), $10.00 spent | 20 × 402, $10.00 spent |

Both stores give the same results. The 429s while holds are open and the 402s
once money is spent stay separate. With $0.01 actuals, the first wave refuses
before anything is spent, and the retry wave refuses at $0.20, 2% of the window.

## Recommendation

Use per-attempt holds. When holds overestimate and calls run in parallel,
whole-chain holds refuse up to 146 of 200 calls that would have fit. Where they
refuse, the window ends 18–77% used out of a possible 80%. In the same cells,
per-attempt holds refuse 0–39 and end 68–80% used, across every run above. Whole-chain holds also block a chain whose first backend alone would
fit. When estimates are accurate, the two strategies behave the same. The cost
of per-attempt holds is about 20% more hold rows and lock acquisitions, and this
run cannot tell that cost apart from noise.

The strategy does not fix the $10 window. There a single hold is 50× the actual
cost. Fixing that needs a smaller hold: a price nearer the observed cost, or a
hold that shrinks as the backend's costs are learned. A 429 should tell the
client to retry soon, because the room comes back once holds settle. A 402
should not, because the money is spent.

## Gateway load test

`load.py` measures the real Gateway end to end. It starts `webrouter-gateway up` in a process of its own on an empty
PostgreSQL database, sends searches over REST at a fixed rate, and lets a fake vendor answer at once. It makes no paid
calls, and refuses a PostgreSQL server that is not on this machine.

The targets are 500 reserve-and-settle pairs per second, with a p99 below 10 ms for the SQL of one pair.
The Gateway holds each attempt on its own, so whole-chain holds are not measured here: the comparison above covers them.

```bash
uv run --all-extras --all-packages python -m benchmarks.gateway.load \
    --postgres-url postgresql://postgres@127.0.0.1:5432/postgres --out /tmp/load.jsonl
```

The user in the URL must be a superuser, because the disk check reads the server's data folder. Run PostgreSQL
natively: a server in a container fails that check.

A result holds for the disk it ran on. Two of a call's commits write, and the second of them holds the one lock that
orders the event outbox. The time of a commit therefore limits the rate. On macOS, PostgreSQL's default commit does not
wait for the drive to store the data, so it costs far less than a durable one. Start the server with
`wal_sync_method=fsync_writethrough` to measure durable commits there. Every row records the setting under `postgres`.

### Runs

Each run but `direct` has a database of its own, dropped afterwards, also after a failure. The file must be new.
Start one load test at a time: two at once spoil each other's numbers, and can mix their rows in one file.
The file gets one row per run:

| Row | What runs |
|---|---|
| `ramp` | Ten rising rates up to the target. It stops at the first one the Gateway does not hold. |
| `direct` | The same searches through the library, with no Gateway. |
| `untimed` | A short run without the SQL timing. |
| `timed` | The same run with it. The difference from `untimed` is what the timing costs. |
| `many-teams` | The short run spread over 50 teams, each with its own key and budget. |
| `long` | The long run, an hour by default. |

A rate is held when no call is unsent, every answer is a 200, and the queue does not grow. The queue grows when the
calls open at the end outnumber those open halfway by more than 1% of the run's calls. That allowance is at least one
call, and at most a tenth of `--in-flight`.
The later runs use the target rate if the ramp held it, and otherwise 90% of the highest rate it held. An hour above
that rate would only measure a growing queue.

`--processes N` starts N Gateway processes on the one database and gives each a team of its own, in every run but
`direct` and `many-teams`. One process can use only one core, and one team's calls wait for each other in any number
of processes.

With one process, one shared budget is the worst case: every call of `long` updates the same two rows, the team's
budget and the key's daily ledger. `many-teams` removes that contention, so with one process its difference from
`timed` is the cost of sharing a budget. Both still take the one lock that orders the event outbox.

### Fields

- `held`: whether the run kept its rate. The percentiles of a run that did not are too low, because unsent calls have
  none.
- `latency_ms`: from the moment a call was due to its answer, for calls answered with a 200. Unsent calls have none.
  Its p50 minus the p50 of `direct` is roughly what the Gateway and the HTTP request to it add. The other percentiles
  do not subtract.
- `sent_late_ms`: how late the sender was. The run stops with `sender-limited`, and writes no row, when calls go out
  over 100 ms late for 5 seconds on end. It also stops when over 1% of its calls are that late and they add up to more
  than a second's worth. A smaller delay is not caught, and can tip `held` for a rate near the limit.
- `unsent`: calls that came due with `--in-flight` calls already open. They are counted and never sent.
- `sql_ms`: time one call's reserve and settle spend in the database driver, lock waits and commits included.
- `ledger_ms`: the same two steps start to end. It adds the wait for a pooled connection and the Python between.
- `gateway_cpu_s`: processor time of each Gateway process, the fake vendor included. Close to `seconds` means its core
  is full.
- `lock_waits`: connections waiting for each kind of lock, sampled every second.
- `timeline`: the memory of all the Gateway's processes, the database size, and the budget table's dead rows and size,
  over the run.
- `tables`: each table's row changes, dead rows, vacuums and sizes. `hot_ratio` is the share of updates that touched
  no index.
- `holds`: holds by state after the Gateway stopped. Any state but `settled` is a hold left behind.

`tables`, `holds` and `database_bytes` include the 60 warm-up calls before each run; the timings do not. Every
timing is within 1%.

### Results

**The 500 pairs per second were not reached in any setup. Of the rates below, the SQL p99 was under 10 ms only at 45
calls per second.** Measured on 25 December 2026 with PostgreSQL 16 on one 12-core Mac. The sender, the Gateway and
PostgreSQL shared it. Run it on separate machines before you size a deployment from it. The code included the change
that lists the credentials to mask once per answer; without it, one process holds 30 to 50 calls per second. The Gateway
has since dropped one transaction per call that wrote nothing; the runs were not repeated.

The highest rate each setup held, in steps of 6 seconds, with commits not flushed to the disk (the macOS default):

| Gateway processes | Teams | Held | Next step, not held |
|---|---|---|---|
| 1 | 1 | 150/s | 180/s |
| 4 | 4 | 400/s | 450/s |
| 6 | 6 | 400/s | 450/s |

With one and four processes, each Gateway process used 97% of a core or more in the step that was not held.

The rates below are chosen ones, under what each setup held. The hour's run took 3,600 seconds, the run at 126 calls
per second 30, and the others 60:

| Run | Rate | Commits | Latency p50 / p99 | SQL p50 / p99 |
|---|---|---|---|---|
| 1 process, 1 team | 45/s | not flushed | 14.1 / 17.6 ms | 7.7 / 9.0 ms |
| 1 process, 1 team | 27/s | flushed | 24.1 / 30.7 ms | 16.9 / 22.1 ms |
| 4 processes, 4 teams | 126/s | flushed | 23.7 / 36.3 ms | 17.0 / 28.6 ms |
| 4 processes, 4 teams | 300/s | not flushed | 8.9 / 47.5 ms | 3.5 / 29.8 ms |
| 4 processes, 50 teams | 300/s | not flushed | 9.6 / 83.8 ms | 3.8 / 49.4 ms |
| 4 processes, 4 teams, the hour: **not held** | 300/s | not flushed | 9.5 / 240 ms | 3.8 / 140 ms |

**The hour was not held, by a small margin.** 1,079,621 of 1,080,000 calls were answered, all with a 200. The other 379
came due while 200 calls were already open. Timings kept for each minute of this run show more: 96% of the pairs took
less than 10 ms of SQL. The rest came in short stalls: the latency p99 was above 40 ms in 56 of the 60 minutes, and the
slowest call took 1.5 seconds. All four processes slowed down in the same minutes, though they share no team, so the
cause is something they share, not yet found. Another program used half a core or more in 5 of the minutes,
and without those the SQL p99 is still 127 ms.

What the hour left in PostgreSQL:

- **Dead rows stayed low.** Vacuum ran 60 times on `budget_windows`, which ended at 0.2 MB after 4.3 million updates.
  99.9% of those updates touched no index.
- **No update of `budget_reservations` was index-free** (`hot_ratio` 0): each settle writes to the table's indexes.
- **The database grew by about 1.4 KB per call**, to 1.5 GB.
- **No hold was left behind.**

A separate 60-second run at 300 calls per second also logged the time PostgreSQL itself spent on each statement. The
median was 0.3 ms for all of a reserve and 0.4 ms for all of a settle, commits included, while `sql_ms` had a median of
4.5 ms. Most of `sql_ms` is therefore time outside PostgreSQL, in the busy Gateway process.
