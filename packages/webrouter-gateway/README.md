# webrouter-gateway

A self-hosted gateway in front of [WebRouter](https://github.com/Nimbleway/webrouter): one REST and MCP
endpoint for a team, with its own keys, budgets and configuration, calling the vendors with the
operator's keys. It is in development: so far it holds the package, the `webrouter-gateway` command,
the `gateway.yaml` loader, its storage, and the REST API and MCP tools that `up` serves.

WebRouter itself does not need it. `pip install webrouter` stays the whole install for calling vendors
directly from your own code or agent, with no database, server or migration.

## Install

The Gateway is not on PyPI yet. Until it is published, run it from a checkout of
the WebRouter repository:

```bash
uv sync --all-packages
uv run webrouter-gateway --help
uv build --package webrouter-gateway   # builds its wheel and sdist into dist/
```

## Run

`webrouter-gateway up` opens the database (SQLite is created and migrated under its process lock;
PostgreSQL must first be brought up to date with `webrouter-gateway migrate`), then serves two listeners:
data on `127.0.0.1:4000` and admin on `127.0.0.1:4001`. The admin listener serves the key and team API
under `/admin/v1`. Both listeners answer the health and readiness probes, and the admin listener also
serves `/metrics` (see [Health, readiness and metrics](#health-readiness-and-metrics)). The data
listener serves the REST API under `/v1` and MCP at `/mcp` (see [MCP](#mcp)), to callers with a virtual key.
The admin listener binds loopback only. The data listener binds anything else only when
`server.client_ip` is in forwarded mode and names the TLS proxy in front of it. The Gateway does not
terminate TLS itself. Both ports are bound before either serves, so a taken port stops the command with
exit code 1. SIGTERM stops new calls and waits up to 10 seconds for open calls to finish. It cuts off the
rest with a 503 `gateway_stopping`, waits up to 10 more seconds for their holds to settle, and exits 0.
Before it exits, open [browser sessions](#browser-sessions) get up to 10 seconds to close.
A second signal does not shorten these waits. Once open calls have finished or been cut off, a stop also
waits up to 12 seconds for a budget-hold recovery pass (see below) or a [budget alert](#budget-alerts) check
that is already running. Either can wait longer than that on a database lock. The stop then logs a warning and
leaves it: the database undoes the write that was cut off, and a later pass does the work again. An alert that
was being sent goes out again after 5 minutes.
The 12 seconds run alongside the other waits, so a stop takes up to 22 seconds, or 30 with browser sessions on.
It can take longer when charging a browser session waits on a database lock.
Give the process 30 seconds to stop, or 40 with browser sessions on: `docker stop` kills it after 10 by
default, so set `--stop-timeout` (or `stop_grace_period` in Compose) to that.

`up` needs a master key: 32 random bytes in base64, which `openssl rand -base64 32` prints. Set it in
`WEB_ROUTER_GATEWAY_MASTER_KEY` or `secrets.master_key`. Without one, or with a malformed one, `up`
exits with code 2 before it opens the database, and the error never shows the key. The Gateway signs
each REST request it records with a key derived from it, so a retry can be matched to the call it repeats.
Without the key that signed a request, its retry fails with a 503 until the record is gone. A completed
call's record expires 24 hours after it; a call whose outcome is uncertain keeps its record. To change the
key, see [Rotate the master key](#rotate-the-master-key).

Its image is built from `packages/webrouter-gateway/Dockerfile`; [deploy/compose](../../deploy/compose/README.md) runs it on one host.
OpenTofu and Terraform examples run it on [AWS ECS](../../deploy/terraform/examples/aws-ecs/README.md) and on
[Google Cloud Run](../../deploy/terraform/examples/google-cloud-run/README.md).

## MCP

The data listener serves MCP over streamable HTTP at `/mcp`, with the same virtual key in
`Authorization: Bearer <key>`. A `search`, `extract` or `answer` call takes the same path as the matching
REST call: the key's grant, limits, budget hold and charge, so one call is billed once whichever way it
arrives. [Browser sessions](#browser-sessions) are offered over MCP only.

- `tools/list` shows `search`, `extract` and `answer` for the methods the key's grant allows. It shows the
  `browser_*` tools when the grant allows [browser sessions](#browser-sessions), and `fetch_raw` beside any
  of these. A key that may call none sees no tool. `live_data` is REST only for
  now: it is not listed over MCP, and a call to it there is refused.
- Every `search`, `extract` and `answer` call runs as `auto`: the Gateway picks the vendor and falls back to
  the next one when it fails. The tools take no `vendor`, `mode`, `vendor_options`, `provider_options`,
  `optimize_for`, `profile` or `prefer`. A `vendor`, or the older `provider`, that a client still sends is
  ignored, and the result's `note` says so; the others are refused by name. Only REST takes `vendor`. The
  vendor that answered is in the result's `_meta["webrouter/vendor"]`, not in the text the model reads.
- A tool lists an option, or a value of one, only when a call with it could run now. That takes a vendor the
  key may use that serves it, at a price the policy and the key's cap allow. A new vendor key or price
  changes the list. A method with no vendor stays listed, and its description says that an admin needs to
  add a key for one, or allow this key to use it.
- `effort` and `search_depth` are hints. When no vendor the key may use can honor one with the rest of the
  call, the call runs without it, holds the price of the request sent, and says so in `note`. Every other
  option narrows the results and is never left out: the call is refused, and `details.fields` names the
  option. REST leaves nothing out.
- One exception: when the vendors with the `index` asked for fail, the general web is searched instead, and
  `note` says so. With no vendor for that `index`, the call is refused.
- Each `search`, `extract`, `answer` and `browser_read` result carries a handle. `fetch_raw` returns the
  backend's payload for it, free, one page at a time, and only to the key that made the call. `offset` picks
  where a page starts and `max_chars` its size, 8,000 characters by default and 262,144 at most.
  `next_offset` starts the next page. Each read
  counts toward the key's rate limits like a call, and any other argument is refused. As over REST, a
  result with a failed URL keeps no payload, and failure text names only the kind of failure. Over both,
  answers and raw payloads have configured credentials masked.
  Handles live in the process, which keeps the most recent ones within a fixed size: a restart, or
  another replica, does not have them. Pages from `browser_read` are kept apart, so these free reads never
  push out a result that a key paid for.
- A retry key goes in the call's `_meta.idempotency_key`, as `Idempotency-Key` does over REST. The browser tools
  refuse a call that has one, since a repeat would run again, except `browser_close`, which ignores it.
- A refusal (budget, rate limit, grant, bad arguments) comes back as a tool error whose text is the
  REST error body, with `details.retry_after` in seconds when waiting helps. A missing or wrong key
  gets the REST 401 before any MCP message is read. Each HTTP request is a POST of one JSON-RPC message
  within the REST body limit; batches are refused. A stop that cuts a call off answers the REST 503.
- The server's instructions and its `search` and `extract` descriptions ask an agent to prefer these tools
  over its built-in web search and fetch for public pages. An agent may still pick its own unless its
  settings turn them off (Codex: `web_search = "disabled"`; Claude Code: deny `WebSearch` and `WebFetch`).

The admin listener serves no MCP.

## Browser sessions

An agent can open a cloud browser over MCP, act on a page and close it. Sessions are off by default. To
offer them, turn them on and name `browser` among the allowed methods:

```yaml
credentials:
  - { id: steel-main, vendor: steel, values: { api_key: env:STEEL_API_KEY } }
credential_sets:
  - { id: default, members: [steel-main] }
policy:
  default: { methods: [search, extract, answer, browser] }
browser:
  enabled: true
  vendors: [steel, browserbase, hyperbrowser]
  max_sessions: 10
```

- **Permission is explicit.** With no `policy.default.methods`, a key may call every method except
  `browser`. Naming `browser` lets **every** data key of the Gateway open sessions: one key alone cannot be
  given or refused them. Each key's and team's budgets still limit what its sessions may cost.
- **The first usable vendor opens the session.** Only the three vendors above are accepted. The Gateway takes
  the first one in `vendors` that the key's credential set holds, and tries no other when that open fails.
  With none of them, the tools are still listed and `browser_open` is refused.
- **The tools** are `browser_open`, `browser_goto`, `browser_snapshot`, `browser_click`, `browser_type`,
  `browser_press`, `browser_read`, `browser_screenshot` and `browser_close`. Profiles, proxies, stealth and vendor
  options are not offered. `browser_open` takes no arguments, and CAPTCHA solving is turned off at the vendor,
  unless you [offer it](#captcha-solving).
- **A session ends by itself** 10 minutes after it opened, or after 5 minutes without an action. The vendor
  is sent the 10 minutes as its own limit too. It also ends if its budget hold is lost. An action still running
  at the end gets an error instead of its answer.
- **A session is billed by the minute**, rounded up, at the vendor's list price. `browser_open` holds the price of
  all 10 minutes against the key's and the team's budgets. It is refused when they, or the most one call may cost,
  do not cover it. The end of the session charges the minutes used and frees the rest.
- **A failed open or close can cost all 10 minutes.** That is the charge when an open times out or its answer is
  lost. So is it when the vendor does not confirm the end, since it may bill for them. The log then names the
  vendor. An open that the vendor clearly refuses, such as for a bad key or a rate limit, is charged nothing.
  If the store fails while a session is being settled, the whole hold is charged later. When the
  vendor does not confirm the end or the store fails, the answer of `browser_close` has a `note` that says so.
- **Actions are free.** `browser_open` and each action count toward the key's and the team's limits, but not the
  lane's. A `browser_close` of the key's own session counts toward none, so a key over its limit can still end
  it. A screenshot over 8 MB is refused, with a hint to take it without `full_page`.
- **A page's text is cut at 160,000 characters**, so one large page cannot hold up other callers. The answer then
  says so, and `fetch_raw` returns the same cut text. A page of tens of megabytes still uses that much memory
  while it is read.
- **A session belongs to the key that opened it.** Any other key gets the answer an unknown id gets. No answer
  carries the vendor's session id or its connection and live-view URLs. The answer of `browser_read` names the
  vendor in `_meta["webrouter/vendor"]`, not in the text the model reads.
- **Private addresses are refused** unless `policy.default.allow_private_networks` is `true`. `file:` URLs
  are always refused. Domain rules are not enforced yet, so `up` refuses to start when sessions are on and
  `policy.default.domains` has a rule.
- **A session lives in the process that opened it.** With several replicas, route each key to one replica
  (sticky routing). Another replica answers as for an unknown id. After a crash, the vendor's limit ends the
  session and the Gateway charges the whole hold. A normal stop closes every session and charges the minutes
  used. It waits 10 seconds for the vendors; a session still open then is charged as after a crash.
- **The session limits are per process too.** A key has one session at a time, and `max_sessions` caps all keys
  together, in each process. A key whose calls reach several replicas can have one session on each.
- **A client that hangs up during `browser_open`** does not stop it: the session opens and is billed. The key's next
  `browser_open` is refused with that session's id, so the client can use it or close it.

The Gateway needs no local Chromium, but it must reach the vendor's browser host directly (see
[Outbound proxy and CA](#outbound-proxy-and-ca)).

### CAPTCHA solving

An agent can ask for a session in which the vendor solves the CAPTCHAs it meets. Offer it by naming the sites
and a price:

```yaml
browser:
  enabled: true
  captcha:
    sites: [example.com]
    session_usd: 0.05
```

- **The agent asks per session**, with `browser_open`'s `solve_captchas: true`. Without a `captcha` section the
  argument is not listed, and is refused. No other permission is needed: every key that may open a session may ask.
  The library's own `browser_open` needs the user's consent for this; here, your `captcha` section stands in for it.
- **The fee is flat, and charged even when no CAPTCHA appears** or one is not solved. `session_usd` is added to
  the minutes of each such session: to the hold when it opens and to the charge when it ends, also when that is
  all 10 minutes. An open that the vendor clearly refuses still costs nothing. The Gateway does not read what a
  vendor solved, so it cannot charge by the CAPTCHA.
- **Only Browserbase and Hyperbrowser solve**, on their paid plans; their price pages list no charge per solve.
  Your plan must include solving: on a free plan, Hyperbrowser refuses the open, which costs nothing.
  Steel bills each solve, so no hold could cover a session's worst case. Such a session passes Steel over, and is
  refused when the key can use neither of the others.
- **Such a session opens pages only on `sites`** and their subdomains. A page elsewhere is refused, also when a
  click or a redirect leads there. Frames, scripts and images may come from any site, since CAPTCHAs do. On an
  allowed page, the agent sees another site's frame in `browser_snapshot` and `browser_screenshot`, and can click and
  type in it. `browser_read` returns nothing from inside a frame.
- **A redirect is caught only after the vendor's browser followed it.** The agent gets nothing from that page, but
  the vendor may have begun to solve a CAPTCHA on it. An action that was already waiting for an element when the page
  redirected may also have clicked or typed on that page before it was refused. The session's tab then leaves the
  page. A tab that opened there by itself is closed, at the next action at the latest.
- **A page can also move by itself between two actions**, or open a tab that goes elsewhere. The next action is then
  refused without being run, every other tab is closed and the session's tab starts again from a blank page.

## Keys

`webrouter-gateway admin bootstrap` prints the first admin key once. `webrouter-gateway admin keys create
NAME` makes a virtual key, with optional `--limit`/`--period` budgets and `--allow-cidr RANGE` (repeat it)
to accept calls only from those client ranges. A key's ranges cannot be changed: to change them, disable
the key and create a new key under a new name.

Every key belongs to one team. Without `--team TEAM`, a key goes to the `default` team, and the key
commands and the `/admin/v1/keys` routes (with `?team=TEAM`) find a key by its name in that team. A team
must exist before it takes keys: a team `gateway.yaml` sets always does, and other teams are made with
`webrouter-gateway admin teams create TEAM` or `POST /admin/v1/teams`.

- `admin teams list`, `show TEAM`, `add-member TEAM MEMBER` and `remove-member TEAM MEMBER` manage the
  team and its member list. Membership alone grants nothing: a member manages keys only with a credential
  an admin issues, as below. A key's `--owner` need not be a member.
- `admin teams delete TEAM` refuses while the team holds an enabled key, and names up to 20 such keys
  by name. A deleted team's name stays taken, and its keys cannot be switched back on unless `gateway.yaml` names it.
- `POST /admin/v1/keys` takes the new key's team as `team` in the body or as `?team=`.
- A team `gateway.yaml` sets cannot be created or deleted here; change it in the file.
- A team made here has no team budget and no lane, so a budget on another team, `default` included, does
  not cover its keys. Name it in `gateway.yaml` to give it a budget, a lane or its own limits, or give
  each of its keys a budget: `--limit`/`--period` on `keys create`, or `admin keys budget` for one it has.
- A service account holds keys for a team rather than a named person, such as a bot's or CI's.
  `admin service-accounts create TEAM NAME` (or `POST /admin/v1/teams/TEAM/service-accounts`) makes one,
  and `admin keys create NAME --team TEAM --service-account NAME` gives it a key; a key has an owner or a
  service account, not both. `admin service-accounts revoke TEAM NAME` disables every key it
  holds in the same write, effective within a second without a restart; its keys cannot be enabled again,
  and its name stays taken. A team with a live service account cannot be deleted.
- Every admin key manages every team.

A member credential lets one team member manage their own keys without an admin key. Issue it on the admin
listener with `POST /admin/v1/teams/TEAM/member-credentials/MEMBER`:

```json
{"max_keys": 3, "budget": {"period": "month", "limit_usd": 50}, "expires_in_days": 90}
```

`budget` is required; `max_keys` defaults to 5 and `expires_in_days` to 90. The answer holds the `wrm_`
credential, shown once. Issuing again replaces it at once, and `DELETE` on the same path revokes it.
The answer's `budget_id` is the name [budget alerts](#budget-alerts) use for this member's budget.

With that credential, the member calls three routes on the data listener:

- `POST /v1/me/keys` with `{"name": "laptop"}` makes a virtual key in their team and shows it once.
- `GET /v1/me/keys` lists the enabled keys they made, and what those keys spent of the budget.
- `DELETE /v1/me/keys/NAME` disables one of those keys, and its name stays taken. Only an admin can enable it
  again, even past `max_keys`.

Past `max_keys`, or past 100 new keys in a team in any 24 hours, disabled ones included, a create is refused with
`key_limit_reached`. A new credential does not reset the daily count.

A member credential opens these three routes and nothing else, and no other key opens them. A virtual key
can never make another key.

- All the keys a member makes share the credential's budget, which refuses calls once it is spent. A new
  credential, or leaving the team and joining again, does not reset what was spent in the period.
- Only `GET /v1/me/keys` shows that shared budget. `GET /v1/me` and `keys usage` show a key's own budgets.
- Once a call has used the budget in a period, a new limit waits for the next period. A new `lifetime` limit
  applies at once. A new period type starts a new budget.
- When a credential expires or is revoked, the keys made with it keep working within the budget.
- Removing a member revokes their credential and disables the keys they made. Those keys cannot be enabled
  again until the member is back in the team. The admin view of a key names that member in `issued_by`.
- A key a member makes accepts calls from any address.
- A Gateway process of an older version does not hold calls to this budget. Stop every one of them before you
  issue the first credential.

Every change made with an admin key, a member credential, the `admin` commands, `set-credential` or
`rotate-master-key` adds a row to the database's `audit_event` table. The row holds when, who, the action, the
team, the target, the new values and the outcome. A virtual key is named by its name and its key id, and a member by their
name and their credential's key id. Changes made with the commands are recorded as `operator`, whoever runs them.

- A change that is refused, such as deleting a team still in use, gets a row too. Each admin key, each member
  credential and the commands leave about 100 of these an hour at most. A name that matches no team or key is left
  out, and so is the name of a member or service account.
  A refused budget change also leaves out a `gateway.yaml` team that no change has been made to yet.
- A request or command refused while it is still being read leaves no row, and neither does a call with an
  invalid admin key or member credential, or a member's call over a rate limit.
- A failed `set-credential` or `rotate-master-key` leaves no row either, nor does a rotation that finds the new
  key already in use. Any other change made twice, such as disabling a disabled key, adds a row each time.
- Revoking a service account or removing a member leaves one row, not one more for each key it disables.
- Issuing a member credential records its budget, `max_keys` and days, never the credential.
- No row holds a credential's value, and a name that looks like a Gateway key, or part of one, is masked. Any
  other name, owner or member is recorded as typed.
- A change whose row cannot be written is not made.
- `up` deletes rows after 365 days.
- `webrouter-gateway admin audit` and `GET /admin/v1/audit` print the newest 100 rows as JSON, newest first. Both
  take the same filters: `team`, `actor`, `action`, `since`, `until` and `limit` (at most 1000), as in
  `admin audit --team growth --since 2026-01-31` or `?team=growth&since=2026-01-31`. `since` includes its moment
  and `until` does not; a time without a zone is UTC. A filter matches a name as the log shows it, so names shown
  alike are returned together. For older rows, ask again with `until` set to the last row's `at`; a row written in
  that same microsecond is skipped. Any admin key can read every team's rows; a virtual key or a member credential
  can read none. On SQLite, use the API while `up` runs, because it holds the database.

If the admin key is lost, `webrouter-gateway admin bootstrap --recover` mints another and lists the admin
key ids that still work; `webrouter-gateway admin revoke KEY_ID` retires the lost one for good. Each data
call is held and charged against its key's own budgets, so `keys usage` shows what the key spent
against each budget it has. On SQLite, `up` holds the database, so while it runs read the same numbers
from the admin API at `/admin/v1/keys/NAME/usage`. A key reads its own at `GET /v1/me`: its id, name, team,
owner and service account, the methods and backends it may call, its per-call cap and the `unpriced` policy, and the same budget
view. `backends` is `null` when the key is not limited to some; it does not mean every backend is set up, and a
call to one with no credential still answers 422 `no_backend_configured`. Its `budgets` are the key's own; a call
is also held against its team's budgets, so `team_budget_used_up` is `true` once one of them refuses every call
this period, and `null` when the team has none. A call can still be refused while these show room, when its
estimate is more than the team has left. It shows no other key, no team's spend and no credential.
A read takes the key's and its team's `limits` permits, as a call does, so it counts against their `rpm`.
`policy.default.unpriced` says what happens to a backend whose price for a call is not in the price list, such as
Parallel's default search, or any search with `provider_options`:

- `deny` (the default) passes it over for the next priced backend, and answers 422 when no backend is priced.
- `flat:<usd>`, such as `flat:0.05`, runs it at that price. The price is held before each attempt, whatever the
  number of URLs or results, counts against the per-call cap and every budget, and is charged for a failed
  attempt or an answer that states no cost; a cost above zero that the answer states is charged instead. Set it
  at or above the dearest such call you expect.
- `unmetered` runs it at no price, so one call can pass the cap and the budget; a cost the answer states is still
  charged.

A live data run (`POST /v1/live_data`) is charged its backend's listed `live_data` price, whatever the
source. Only `nimble` and `merchant` have one; under the default `unpriced: deny` a run on `apify`, `brightdata`
or `oxylabs` answers 422, and `unpriced: flat:<usd>` or `unmetered` opens them. The library learns no per-source
cost, so a vendor that bills a source above that price costs the operator more than the key is charged. Listing and
describing sources (`GET /v1/live_data/sources`) is not billed, but the key's grant and rate limits apply.
Every string in a run's `inputs`, or key in it, that starts, in any case and after leading spaces or control
characters (tabs and line breaks are ignored anywhere), with `http:`, `https:`, `ftp:`, `file:`, `ws:`, `wss:`,
`gopher:` or two slashes or backslashes is checked as an `extract` URL is: only a well-formed http(s) URL the key's
URL policy allows passes, at most 50 per call. Other schemes, such as `data:` or `s3:`, a URL inside a longer
string, and a bare host such as `intranet.example/x` are passed to the backend as given. `inputs` may nest 8 deep
and hold 1000 values, keys included.
A source the library refuses without sending any request is a 400, neither sent nor charged. One found missing
by a request (the backend's 404 on the run, or `merchant`'s registry lookup) is settled as any failed attempt is,
at its estimate.
A run's `extra` keeps each failed input's `error_code` and `input`, but the backend's own words in it and in its
page's `document` (a Bright Data failed row's `error`, Oxylabs' parser notes, Nimble's warnings) are replaced with
the Gateway's (a list stays a list), and an answer that held any leaves out `raw` even with `include_raw=true`;
an empty value is left as it is.
A running call keeps its hold. A hold left behind is charged at its estimate and marked assumed. That covers a
hold whose process died, as in a crash, and one whose call ended but the store could not record that end (a
failed settle or release). `up` looks for such holds as it starts and then every minute, and charges one 11 to 12 minutes
after its call last renewed it. A call still running that is charged this way, because the store missed its
renewals or the clock jumped, is corrected to its actual cost when it settles.

## Usage

`webrouter-gateway team-usage TEAM --from DATE --to DATE` counts the charges that are new, then prints one
team's days as CSV, by key owner or service account, vendor, method and outcome. Days are UTC and both dates
are included.
On SQLite, stop the Gateway first: one process owns the database. Charges with no recorded team go to
stderr, with settled and unconfirmed amounts apart. An owner that a spreadsheet would run as a formula, such as
one that starts with `=`, is printed with a `'` in front.

A budget's period is a day, an ISO week (from Monday), a month or the key's whole lifetime. Periods start at
local midnight in `budgets.timezone`. When `gateway.yaml` leaves it out, `webrouter-gateway admin timezone
Europe/Berlin` sets the zone; the default is UTC. `team-usage` counts UTC days whatever the zone. After a change,
a running period ends at its old end, or when the date moves on in the new zone, whichever is later. A period that
was already running when you upgraded to this release may end sooner, so let it finish before you change the zone.

Stop every older Gateway before you run `migrate` for this release. An older one fails every call on a key with a
lifetime budget, and it ignores the zone that `admin timezone` stored, which can give a key budget a second limit.
It also leaves the changes made through it out of the audit log.
Go back to it only if you use no lifetime budget, stored zone or service account, and no member has made a key.
Taking the database itself back to an older schema turns off the keys members made, and they stay off after you
upgrade again. Have the members make new keys instead of enabling the old ones.

A changed limit applies from the next period; a new lifetime limit applies at once. A budget added mid-period
starts at zero. One cleared and set again in the same period keeps its spend, and its old limit until the next
period. A lifetime budget keeps its spend too: to give the key more room, raise the limit.

## Configuration

Everything is optional. With no file, the Gateway uses its defaults and the `WEB_ROUTER_GATEWAY_*`
variables below. A file named by `--config` or `WEB_ROUTER_GATEWAY_CONFIG` adds the rest:

```yaml
server:
  data:  { host: 127.0.0.1, port: 4000 }
  admin: { host: 127.0.0.1, port: 4001 }
  client_ip: { mode: direct, trusted_proxies: [] }
database:
  url: env:WEB_ROUTER_GATEWAY_DATABASE_URL
secrets:
  master_key: env:WEB_ROUTER_GATEWAY_MASTER_KEY
credentials:
  - { id: tavily-main, vendor: tavily, values: { api_key: env:TAVILY_API_KEY } }
credential_sets:
  - { id: default, members: [tavily-main] }
```

- **Secrets are references, never values.** This covers the database URL, the master key, every credential
  value and every notification address. Each is `env:NAME` (an environment variable) or
  `file:/absolute/path` (a file whose contents are the secret; one final line ending is dropped). A literal value there is refused, and an
  error never repeats it. A secret is used exactly as stored: one that starts or ends with whitespace is
  refused rather than trimmed. A credential's secret is read when a call needs it. As `up` starts, it
  prints a warning naming each unset or empty `env:` variable a credential uses, then serves anyway. Each call
  that uses a credential set holding that credential fails with a 503 until `up` restarts with the variable set.
  With `routing.external_routers` on, `up` also warns about a routing profile's unset key, which fails, in the
  same way, each search, extract or answer that names no `vendor`, or `vendor: auto`, on that profile's teams.
- **The file is locked.** A section the file sets cannot be changed from the admin API, the admin MCP
  server or the CLI, so a team can keep it in git. Setting any key of a section locks the whole
  section. In `credentials`, `credential_sets`, `lanes` and `teams` each entry the file defines is
  locked by its id instead, so entries added at runtime can sit beside them. A key set to `null`, at
  any depth, counts as left out, and a section left empty or holding only nulls locks nothing.
- **Unknown keys are errors**, as are duplicate keys, duplicate ids and references to ids the file
  does not define.

`webrouter-gateway export-config` prints the effective configuration, with secrets still as
references, or every problem it found, by where it is and why: never by the offending value. A key
or alias that does not read like a gateway.yaml key, such as a pasted secret, shows as `(hidden)`.
It shows only what the file and the environment set, never what the database stores:
`webrouter-gateway admin timezone` prints the budget time zone in use.

| Variable | Sets |
| --- | --- |
| `WEB_ROUTER_GATEWAY_CONFIG` | Path to `gateway.yaml` |
| `WEB_ROUTER_GATEWAY_HOST`, `_PORT` | `server.data` |
| `WEB_ROUTER_GATEWAY_ADMIN_HOST`, `_ADMIN_PORT` | `server.admin` |
| `WEB_ROUTER_GATEWAY_CLIENT_IP_MODE`, `_TRUSTED_PROXIES` | `server.client_ip` (proxies comma-separated) |
| `WEB_ROUTER_GATEWAY_DATA_DIR` | `data_dir` |
| `WEB_ROUTER_GATEWAY_LOG_LEVEL` | `logging.level` |
| `WEB_ROUTER_GATEWAY_DATABASE_URL` | `database.url`, as a reference to the variable |
| `WEB_ROUTER_GATEWAY_MASTER_KEY` | `secrets.master_key`, as a reference to the variable |

A variable fills only what the file leaves out. One that disagrees with the file is an error rather
than a silent override. The last two are the exception: when the file already gives a reference for
that setting, the file's reference is used and the variable is ignored.

### Limits

The `limits` section caps how many calls each virtual key and each team may run at once
(`max_concurrency`) and start per rolling minute (`rpm`). A lane can have `limits` of its own, shared by
every call of the teams on it. Each call takes its key, team and lane permits before it resolves a URL or
calls a vendor, and holds them until it ends, fallbacks included.

```yaml
limits:
  key:  { max_concurrency: 4, rpm: 60 }
  team: { max_concurrency: 16 }
  wait_seconds: 2
lanes:
  - { id: live, sets: [{ set: default }], limits: { max_concurrency: 32 } }
  - { id: bulk, sets: [{ set: default }], limits: { max_concurrency: 4, rpm: 120 } }
teams:
  - { id: research, lane: live, limits: { max_concurrency: 32, rpm: 600 } }
  - { id: crawler, lane: bulk }
```

- **Each process counts alone.** Counts live in one Gateway process's memory, so N replicas allow up
  to N times each limit, and a restart clears every count.
- **A team's own `limits` replace the whole team default.** A team that sets only `max_concurrency`
  has no `rpm`. A team `limits` that sets nothing, such as `{}` or `{rpm: null}`, keeps the default.
- **Only a team's `lane` puts its keys on a lane.** A team that names no lane, or that `gateway.yaml` does
  not list, has no lane limit. Its calls can use the same vendor accounts outside every lane's limits.
- **A full lane leaves the others alone.** With `bulk` at its limit, `live` still has all its slots. More
  credential sets in a lane, or new secrets in one, add none.
- **`GET /v1/me` and `fetch_raw` skip the lane.** They count toward the key and the team only. Reads of the
  live data catalogue count toward the lane too.
- **Browser sessions sit outside the lanes.** An open session holds none of a lane's slots. Instead,
  `browser.max_sessions` caps the sessions open in each Gateway process.
- **`rpm` counts every call let in, whether or not a vendor is called.** A call counts toward each of its
  key, team and lane limits. It still counts when it is refused afterwards, for a URL it names or for its
  budget. So does a repeat of a retry key. One team's refused calls can use up a lane's minute for the other
  teams on it. A call refused by a limit counts toward none.
- **`wait_seconds` covers concurrency only.** A call at a concurrency cap waits up to that long (0 to
  60, default 0) for its key, team and lane slots together. A call already over a rate is refused at once,
  and one whose rate filled while it waited is refused when its slots come free.
- **A refusal is a 429.** It carries the code `concurrency_limited`, `lane_saturated` (a lane at its
  `max_concurrency`) or `rate_limited`. It also carries the scope (`key`, `team` or `lane`) and
  `retry_after` in whole seconds, which the `Retry-After` header repeats.

### Several accounts on one lane

A lane can split its teams' calls across several credential sets, such as two accounts with the same vendor:

```yaml
credentials:
  - { id: tavily-main, vendor: tavily, values: { api_key: env:TAVILY_API_KEY } }
  - { id: tavily-spare, vendor: tavily, values: { api_key: env:TAVILY_SPARE_API_KEY } }
credential_sets:
  - { id: main, members: [tavily-main] }
  - { id: spare, members: [tavily-spare] }
lanes:
  - { id: bulk, sets: [{ set: main, weight: 3 }, { set: spare }] }
teams:
  - { id: crawler, lane: bulk }
```

- **`weight` sets each set's share**, a whole number from 1 to 1000, by default 1. Here `main` gets about three
  calls in four. Each call draws its set at random, so a few calls can split unevenly.
- **A call stays on the set it drew.** A failing or used-up account keeps its share of the calls. A call that
  names no `vendor` can fall back to another vendor in the same set, never to another set.
- **The Gateway's log names the set** when every vendor a call tried failed, or when the set's credentials
  cannot be used, so you can tell which account to fix.
- **Give each account its own set.** A set can hold only one credential per vendor: a call to a set with two
  is refused.
- **Every set of a lane must hold the same vendors.** The Gateway refuses to start otherwise, since a call
  that names a vendor would fail on the sets without it. It also refuses a set listed twice. Use the same
  kind of credential for a vendor in each set, such as an API key in both: the Gateway does not check that.
- **The lane's `limits` count all its sets together.**

### Timeouts

With no `vendor` named, the Gateway tries a key's vendors in order. The `timeouts` section says how
long it waits for one before it tries the next, and how long a whole call may take. These are the
defaults, in seconds, each above 0 and up to 600:

```yaml
timeouts:
  vendor_seconds: { search: 15, answer: 15, extract: 90 }
  call_seconds: 300
```

- **A slow vendor is cut off** once it has used its method's `vendor_seconds`, and the next one is tried.
- **The last vendor that can run is not cut off.** It may use what is left of `call_seconds`, up to the
  vendor's own request timeout. A vendor counts as the last when the others are cooling down, not
  granted to the key, over its cost cap per call or known to refuse the request's options. The same holds
  for one the call names with `vendor`. This is decided when the vendor starts: one that starts cooling
  down later does not extend its time. A few vendors check a limit only when their turn comes, such as the
  longest query Firecrawl and AgentCore take: the slow vendor before one is still cut off.
- **`call_seconds` bounds all of a call's vendors together.** It starts once the Gateway has priced the
  call and held its budget. A call that reaches it ends with `vendor_error`. Each
  `vendor_seconds` must be lower, so that a second vendor has time to answer: to set `call_seconds` to 90
  or less, lower `extract` too. A vendor whose measured p90 latency is above the time left is not tried,
  even when it is the only one or the vendor before it was cut off, so keep `call_seconds` well above
  your vendors' usual times.
- **A cut-off vendor is still charged for.** It may bill for the work it started, so its attempt is
  recorded as failed and charged at its list price, or by the `unpriced` policy when it has none. When
  only some URLs of an extract were cut off, the attempt counts as answered and is charged at the list
  price of them all, or at the cost the vendor stated for the URLs it read.
- **A vendor cut off three times in a row is passed over for 30 seconds**, by every call that shares its
  credentials, while another vendor can answer.
- **`live_data` runs keep their vendor's own time limit.** They name their vendor and can take minutes.
- **An `index` search may try a vendor twice**, for the index and then for the general web. Each try is
  its own attempt with its own charge. The first is cut off when any vendor, itself included, may still
  search the general web.
- **Each REST `search`, `extract` and `answer` response has a `decision`**: the vendors tried, how each failed and
  its estimated cost.

The defaults come from the calls that answered in this repository's benchmarks. In the vendors' default
modes, the slowest search and the slowest answer took under 10 seconds. Deep search modes took up to 53
seconds, and any caller can ask for a slower mode with `search_depth` or `effort`, which share the one
`search` limit: raise it if your callers set them. Only nine extracts are recorded, all from one vendor,
and the slowest took 61 seconds.

A team or key budget that runs out is found only when the next vendor's turn comes. In that case the
slow vendor before it has already been cut off, and the call fails.

#### Proxies in front

A call sends nothing until it answers. So every load balancer and proxy in front of the Gateway must let
a request stay silent for longer than the call can last. That is `call_seconds`, plus
`limits.wait_seconds` when calls can wait for a concurrency slot, plus a few seconds to price the call
and send its answer. With the defaults, that is a little over 300 seconds.

- **Raise the proxy's read or idle timeout.** nginx's `proxy_read_timeout` and an AWS Application Load
  Balancer's idle timeout are both 60 seconds by default. A Google Cloud backend service's timeout is
  30 seconds by default. All three are too short for the defaults here, so raise them, and again each
  time you raise `call_seconds`.
- **Close idle connections before the Gateway does.** The Gateway keeps an idle connection open for 620
  seconds, so a proxy's idle timeout towards the Gateway must be shorter. Otherwise a request sent on a
  connection the Gateway is closing fails with a 502. An AWS Application Load Balancer has one idle
  timeout for its client and its Gateway connections alike, so it must outlast a call and stay under
  620 seconds. Behind one, keep `call_seconds` plus `limits.wait_seconds` under 600.
- **Clients that connect directly hold their sockets longer.** After a call, each quiet client keeps its
  connection open for up to 620 seconds. Many of them can use up the Gateway's open-file limit, and new
  clients then get no answer. If clients connect directly, raise that limit or keep a proxy in front.
- **A proxy that gives up early does not stop the call.** The call still runs to its end and is charged
  once, but the caller never gets the answer.
- **`live_data` runs are not covered.** They keep their vendor's own time limit, which can be longer.
- **The Compose deployment's Caddy needs no change.** It sets no read, write or response timeout, so it
  waits as long as the Gateway does, and it closes an idle connection after 2 minutes.

### Routing profiles

A routing profile picks the router that orders a team's vendors when a call names no `vendor`. With
no profile, a team's calls use the library's own `auto` order. Define profiles under `routing` and give a
team one with `profile`:

```yaml
routing:
  external_routers: false
  profiles:
    - { id: cheap, router: optimize_for, options: { optimize_for: cost } }
    - id: ranked
      router: remote
      options: { url: https://router.example.com/route, decision_cost_usd: 0 }
      secret: env:ROUTER_SERVICE_KEY
teams:
  - { id: research, profile: cheap }
```

- **`options` is the router's `router_config`.** `router` takes a name the library's `router=` takes,
  except `auto` and any router asked about none of the calls a profile can order, as below.
  A call that names its `vendor` is never routed, except `vendor: auto`, which runs on the team's profile.
- **`auto` takes no mode, for every team.** `auto` in any case, and `search:auto` on a search, run as `auto`.
  `auto` with a mode (`auto:fast`) or another method's prefix (`extract:auto` on a search) is refused with 400
  before anything is held, whatever `unpriced` says, because one hold could not cover where the call goes.
- **A call holds the price of what its profile sends first**, with the options its router set, such as a deeper
  search. When that costs more than the call first held for, the call's one hold grows to its price before it is
  sent, so a budget with room for it alone serves the call, and one without room refuses it with nothing sent.
  The first hold is taken before the router decides, at the price of the first vendor the estimate lists, so near
  the end of a budget a call can be refused even when its router would have sent something cheaper; what a call
  does not spend is given back when it settles.
- **gateway.yaml holds only a profile the Gateway can build.** When the file loads, the Gateway builds each
  profile's router, with no network call. A misspelled router or option then stops `up` instead of
  failing every call. A profile cannot be named `auto`, and router names cannot have spaces around them.
- **A profile's router must be asked about `search`, `extract` or `answer` calls**, the ones a profile can order.
  Otherwise gateway.yaml does not load, because the profile would change nothing. The Gateway goes by the methods
  the router declares. The library asks `rules` and `data-driven` about none of the three, so neither works on its
  own, and a `fallback` skips them. By default it asks `llm` about none of them either, and `gemini` and
  `systemone` about `extract` and `answer` but not `search`.
  To have one of these three asked about searches too, set its `route_tools` option, such as
  `route_tools: [search, extract, answer]`. That list replaces the default. A call the router is not asked about
  runs in the library's own `auto` order.
- **Local routers need no network.** `optimize_for` (and its older names `preferred` and `cheapest_first`), and a
  `fallback` of them, with or without `rules` and `data-driven` beside them, decide on the Gateway's own machine and
  run whatever the switch. A router name an application registered itself, `fallback` and `auto` included, counts as
  a network router.
- **Every other router asks a service over the network and needs `external_routers: true`.** That covers
  `remote`, `llm`, `gemini` and `systemone`, a self-hosted endpoint on the same host included, any installed
  plugin router, and a `fallback` with any such member. While the switch is off, a routed call on such a profile
  is refused with `routing_unavailable` (503), and nothing is sent to the decider or to any vendor. A call that
  names its `vendor` is not routed, so it still runs, and so do live data catalogue reads, which name theirs, and
  the MCP tool list, which asks no router.
- **A network decider is sent the text of each call it routes.** That is the query, or for an extract the URLs,
  with the vendors the key may use. With the switch on, that text leaves for whoever runs the decider.
- **A network router must be declared free.** The Gateway does not count a decider's cost toward any budget.
  With the switch on, gateway.yaml does not load unless each network router in a profile sets
  `decision_cost_usd: 0`: in `options` for a single router, or in each fallback member's own mapping. A
  self-hosted model is the usual case. The Gateway takes `decision_cost_usd` out before it builds the router.
- **A built-in network decider's key is the profile's `secret`**, an `env:` or `file:` reference like a
  credential's. Gateway routers never read keys from the Gateway's environment, and `options` cannot hold
  `api_key` or `api_key_env`. A profile with `remote`, `llm`, `gemini` or `systemone` needs a `secret`; it
  can hold only one such router, and a `fallback` member cannot itself be a `fallback`. In a `fallback`, only
  that member is given the key. A profile with no such router cannot have a `secret`.
- **The key is read on every call.** With the switch on, every search, extract or answer that names no `vendor`,
  or `vendor: auto`, needs the key on a team whose profile has a `secret`, even for a method that the router's
  `route_tools` leaves out. When the key cannot be read, or a built-in decider's key holds a space or a character
  that is not visible ASCII, such a call fails with `credentials_unavailable` (503) before anything is sent. The
  log names the profile. When the key changes, new calls run on a router with the new key, and calls already
  running finish on the old one.

### Client addresses

A key with `--allow-cidr` ranges answers only clients inside them. Any other client gets a 403
`ip_not_allowed` before the call runs. `server.client_ip` says where the client address comes from:

- **`direct`, the default**, uses the connection's peer address and ignores `X-Forwarded-For`.
- **`forwarded`** reads `X-Forwarded-For` only on a connection from a `trusted_proxies` address. It walks
  the hops from the right, skips trusted proxies, and takes the first untrusted hop as the client. A
  connection from any other address, more than 32 trusted hops in `X-Forwarded-For`, or a header with no
  untrusted hop leaves the client unresolved, so a key with ranges is refused.

Behind a reverse proxy, run `forwarded` with only that proxy's address in `trusted_proxies`. The proxy
may append to `X-Forwarded-For` or overwrite it: hops left of the first untrusted one are never read.
Never add a load balancer or node range to a key's ranges: source NAT puts that address on every call,
so the key would accept any client behind it.

### Outbound proxy and CA

HTTP calls to vendors follow the standard variables of the Gateway's process:

| Variable | Sets |
| --- | --- |
| `HTTPS_PROXY` | The proxy these calls go through, as `http://host:port` or `http://user:password@host:port` |
| `NO_PROXY` | Hosts called directly, comma-separated |
| `SSL_CERT_FILE` | A PEM file of the CAs to trust, in place of the built-in public ones |

- Certificates are always verified. Behind a proxy that re-signs TLS, `SSL_CERT_FILE` needs the proxy's
  CA, and the public ones too if any host is called directly.
- In `NO_PROXY`, `corp.example` covers the host and its subdomains, and `.corp.example` only the
  subdomains. `*.corp.example` and ranges such as `10.0.0.0/8` match nothing.
- A value no HTTP client can be built from is refused when the router pool is created, by the variable's name and
  never its value. When the proxy stops or refuses, the HTTP call fails; it is never sent directly.
- `HTTP_PROXY` and `ALL_PROXY` are read too. A proxy variable's lower-case form, such as `https_proxy`,
  wins when both are set.
- The connection that drives a remote browser does not use the proxy. Allow direct access to its host,
  or leave the browser backends unconfigured.

[Network access](https://docs.webrouter.net/production#network-access) lists the hosts to allow, by
backend. A data API's host is `base_url` in its file under `src/web_router/data/vendors/`. One with
a `token_url` also needs that URL's host, and one with a `hosts` map needs each host in it.

## Health, readiness and metrics

`up` answers two probes on both listeners and serves Prometheus metrics on the admin listener:

- `/healthz` is liveness: `200 {"status":"ok"}` while the process answers.
- `/readyz` is readiness. It answers `200 {"status":"ready"}` as soon as `up` answers at all, and
  `503` when a local SQLite file cannot be used. After a stop signal, new connections are refused; a
  probe already in flight may see `503 {"status":"draining"}`.
- When a shared PostgreSQL database fails, `/readyz` answers `200 {"status":"degraded"}`, so the
  replica stays in rotation instead of dropping out with the database.
- `/readyz` checks the database at most once a second and gives up after half a second, inside a 1 s
  probe timeout.
- `/metrics` is Prometheus text, readable only with a scrape token. The token is a separate read-only
  bearer, never an admin key. `/metrics` answers `404` until a token is set or when
  `telemetry.prometheus` is `false`, `401` for any other bearer, and `503` with `Retry-After: 1`
  when the token takes more than a second to read.

```yaml
telemetry:
  scrape_tokens: [env:WEB_ROUTER_GATEWAY_SCRAPE_TOKEN]   # up to two, so a token can rotate
```

The token is read on every scrape, so rewriting a `file:` secret takes effect without a restart. Two
references let Prometheus move to a new token before the old one is removed.

The admin listener binds to loopback only, so run Prometheus or its agent on the same host, or as a
sidecar that shares the Gateway's network namespace.

Every label value is a fixed word from the Gateway's code: a phase, a dependency name or a failure
reason.

Every metric's help text names how to combine it across replicas:

- **Counters**: sum the per-replica rates, `sum by (...) (rate(x[5m]))`.
- **Per-replica gauges** (phase, dependency state): read per replica; sum them for
  a fleet count.

## Credentials in the database

The Gateway's database can hold a credential, encrypted, in place of a variable or file. In
`gateway.yaml`, give the credential `stored: true` instead of `values`:

```yaml
secrets:
  master_key: file:/run/secrets/master   # 32 random bytes in base64: openssl rand -base64 32
credentials:
  - { id: exa-main, vendor: exa, stored: true }
```

Then store its value. The commands read the file that `WEB_ROUTER_GATEWAY_CONFIG` names:

```bash
webrouter-gateway migrate
webrouter-gateway set-credential exa-main api_key             # asks for the value, hidden
webrouter-gateway set-credential exa-main api_key < key.txt   # or one line per name from a file
webrouter-gateway check-credentials
```

`set-credential` replaces every value the credential held. On SQLite, stop the Gateway first: one process
owns the database.

### The master key

The master key encrypts every stored credential. Without it they cannot be recovered, so back it up
separately from the database.

- Create the key with `openssl rand -base64 32`, and set `secrets.master_key` to a variable or file that
  holds it. The Gateway never creates one: without it, `set-credential` exits with code 2.
- `up` exits with code 2 if the key is missing or malformed, and, with a `stored: true` credential in
  `gateway.yaml`, if it is not the one that encrypted the database.

To restore, put the database and the key on the new host and run `check-credentials` before sending
traffic. It fails unless a configured master key opens every `stored: true` credential.

If the key is lost, give each credential a `values:` reference again: the database keeps refusing any
other key.

### Rotate the master key

1. Set `secrets.master_key` to the new key and `secrets.previous_master_key` to the old one, both as
   references, and restart every replica. Either key now opens stored credentials.

   ```yaml
   secrets:
     master_key: file:/run/secrets/master-new
     previous_master_key: file:/run/secrets/master-old
   ```

   If `WEB_ROUTER_GATEWAY_MASTER_KEY` holds the key, put the new key there and the old one in another variable,
   such as `OLD_MASTER_KEY`, then add only `previous_master_key: env:OLD_MASTER_KEY` under `secrets`.

2. Run `webrouter-gateway rotate-master-key`. It moves every stored credential to the new key in one
   transaction: if it is interrupted, nothing has changed, so run it again. On SQLite, stop the Gateway first.
3. Wait until the records signed with the old key are gone: 24 hours after the last replica that had only
   the old key stopped. A call that was interrupted, or whose outcome is uncertain, can keep its record
   longer. Then remove `previous_master_key`, run `check-credentials` to confirm that the new key alone
   opens every credential, and restart every replica. On SQLite, stop the Gateway before the check.

To go back, swap the two references, restart every replica and run the command again. Keep the old key as
long as you keep a database backup from before the rotation: to restore one, set both keys as in step 1,
then run the command again.

- While replicas restart in step 1, a retry fails with a 503 if it reaches a replica without the key that
  signed the first request.
- After step 2, a replica that has only the old key answers calls that need a stored credential with a 503.
- Rotation changes neither the vendor credentials nor the data keys that encrypt them. If the old master key
  leaked together with a copy of the database, replace the vendor credentials too.

## Budget alerts

`up` can post an alert when a budget's spend reaches a percentage of its limit:

```yaml
notifications:
  percents: [50, 80, 100]   # the default
  destinations:
    - { id: ops-slack, kind: slack, url: env:SLACK_WEBHOOK_URL }
    - { id: billing, kind: webhook, url: env:BILLING_WEBHOOK_URL }
```

- Each percentage is alerted once per budget, period, limit and destination. When several are waiting, only the
  highest is sent. Every budget with a limit is covered.
- A hard budget refuses a call that would pass its limit, so its spend can stop just below 100. Keep a lower
  percentage in the list to hear about it.
- Alerts are sent about once a minute from committed spend, by a background task. No call waits for
  an alert to be sent.
- A destination that cannot be reached, answers with an error, or takes more than 10 seconds, is tried again
  every minute. An alert it rejects, with a 4xx other than 429, does not hold up the others.
- When the result is unknown, such as a timeout after the request was sent, the alert is sent again: a
  repeat costs less than a missed alert. No new request is made once the destination's acceptance is recorded.
- An alert interrupted while being sent, by a crash for example, is sent again after 5 minutes with the same `id`.
- Alerts use the variables under [Outbound proxy and CA](#outbound-proxy-and-ca), but read
  `NO_PROXY` by the rules of Python's `urllib`. Write its entries as host names without a scheme: each also
  covers its subdomains, and `*` counts only when it is the whole value.
- `up` does not start when an address is missing, is not http or https, or holds a user name or password.
- `slack` takes an incoming webhook address. `webhook` gets JSON with `id`, `event`, `budget_id`,
  `period_start`, `percent`, `spent_usd` and `limit_usd`; `id` is the same on every
  retry, so a receiver can drop a repeat. A lifetime budget has no period, so its `period_start` is
  `1970-01-01T00:00:00+00:00`. Ids are unique only within one Gateway's database: give
  each Gateway its own webhook address, and clear the ids a receiver has stored when you replace the database.
- Each check covers every open period and any that ended in the last 24 hours, so a Gateway that was down
  catches up. The exception is a period opened before you ran `migrate` for this release. It may get no alert
  if it had ended or was within about a day of its end, and a team budget's may be caught up for less than
  24 hours. A destination given a new `id` counts as new.
- Changing the limit of a lifetime budget starts its percentages again. One that spend has already reached
  under the new limit is alerted in the next check. An alert still waiting for the old limit is held, and goes
  out if that limit is set back.
- Removing a key's budget stops its alerts, those still waiting too. They go on if you set the budget again,
  even for a period that has ended. A team budget removed from `gateway.yaml` can still alert for its last period.
- At the same limit, a percentage already alerted, or skipped for a higher one, is not alerted again, even when
  a charge is later corrected down.

## The browser worker

A second image runs Chromium for browser sessions on your own hosts. It is in development: the Gateway does
not send sessions to it yet. Build it from the repository root:

```bash
docker build -f packages/webrouter-gateway/browser-worker/Dockerfile -t webrouter-browser-worker:local .
```

```bash
docker run --restart always --network browser-1 \
  --read-only --tmpfs /tmp:size=1g --shm-size 1g --memory 3g --pids-limit 1024 \
  --cap-drop ALL --security-opt no-new-privileges \
  --security-opt seccomp=packages/webrouter-gateway/browser-worker/seccomp.json \
  -v "$PWD/secrets/browser-worker-1:/run/webrouter-tls:ro" \
  -e WEB_ROUTER_BROWSER_PROXY=http://browser-egress:4750 webrouter-browser-worker:local
```

A container serves one session over HTTPS on port 9443, then exits with code 0, so `--restart always` gives
each session a new process. It needs:

| Setting | Value |
| --- | --- |
| `WEB_ROUTER_BROWSER_PROXY` | `http://host:port` of the proxy every page goes through. No user or password. |
| `/run/webrouter-tls` | `ca.crt`, `tls.crt` and `tls.key`, readable by user 10001, which the worker runs as. Any client certificate signed by that CA is served, so `tls.crt` must be for server use only (`serverAuth`), and the Gateway's for client use only (`clientAuth`). |
| Seccomp profile | `packages/webrouter-gateway/browser-worker/seccomp.json`, which Chromium's sandbox needs. Written for this worker: it lists the system calls that Python and Chromium may make, and refuses the rest. It is wider than Docker's default profile in two ways: a process without capabilities may create user, process and network namespaces, and call `chroot`. So far it has been tried only on arm64, in Docker Desktop. |
| Network | One that leads out only through the proxy. The worker checks only the first address of each request, and only as it is written in the URL. The proxy must refuse the rest: a redirect to a private address, and a name that leads to one. When a page or another tab is redirected to a private address, the worker also refuses that action or the next one and sends the session's page to a blank page. It closes another tab that ends at a private address. A tab that could not load the address stays open on Chromium's error page. |
| Storage | A read-only root and a tmpfs on `/tmp`, so a restart leaves nothing of the last session. |

The worker exits with code 2, and says why, when:

- the proxy address is missing or not of the form `http://host:port`. It does not try to reach the proxy;
- a certificate is missing or wrong;
- it can open 1.1.1.1, 8.8.8.8 or 2606:4700:4700::1111 on port 443 without the proxy;
- Chromium does not start with its sandbox on, or does not stop. The worker never turns the sandbox off.

It does not check the other settings above. Do not publish its port: only the Gateway should call it.

## Reuse boundary

The Gateway is a consumer of WebRouter, never a part of it:

- The library never imports `web_router_gateway`, and its wheel is built from `src/web_router` alone.
  A library release never waits for a Gateway release.
- The Gateway uses only WebRouter's public API: no module or name that starts with an underscore.
  When it needs something the library does not expose, the library gains a public, provider-neutral
  hook that changes nothing for a caller who does not use it.
- SQL, authentication, team policy, migrations and deployment settings stay in the Gateway.
- Neither package depends on a hosted service or a private package. The Gateway declares its server
  dependencies itself and pins one WebRouter minor.

`tests/gateway/package/test_boundary.py` checks the first two rules on every change.

## License

Apache-2.0, as WebRouter.
