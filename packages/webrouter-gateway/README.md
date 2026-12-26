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
data on `127.0.0.1:4000` and admin on `127.0.0.1:4001`. The admin listener serves the key API at
`/admin/v1/keys`. Both listeners answer the health and readiness probes, and the admin listener also
serves `/metrics` (see [Health, readiness and metrics](#health-readiness-and-metrics)). The data
listener serves the REST API under `/v1` and MCP at `/mcp` (see [MCP](#mcp)), to callers with a virtual key.
The admin listener binds loopback only. The data listener binds anything else only when
`server.client_ip` is in forwarded mode and names the TLS proxy in front of it. The Gateway does not
terminate TLS itself. Both ports are bound before either serves, so a taken port stops the command with
exit code 1. SIGTERM stops new calls and waits up to 10 seconds for open calls to finish. It cuts off the
rest with a 503 `gateway_stopping`, waits up to 10 more seconds for their holds to settle, and exits 0.
A second signal does not shorten these waits. A stop also waits for a budget-hold recovery pass that is already
running (see below), which on PostgreSQL can wait on a locked row.
Open [browser sessions](#browser-sessions) then get up to 10 seconds to close.
Give the process more than 20 seconds to stop, or more than 30 with browser sessions on: `docker stop`
kills it after 10 by default, so set `--stop-timeout` (or `stop_grace_period` in Compose) above that.

`up` needs a master key: 32 random bytes in base64, which `openssl rand -base64 32` prints. Set it in
`WEB_ROUTER_GATEWAY_MASTER_KEY` or `secrets.master_key`. Without one, or with a malformed one, `up`
exits with code 2 before it opens the database, and the error never shows the key. The Gateway signs
each REST request it records with a key derived from it, so a retry can be matched to the call it repeats.
Changing the master key makes retries of requests signed with the old one fail with a 503 until those
records are gone. A completed call's record expires 24 hours after it; a call whose outcome is uncertain
keeps its record. Once a credential is stored in the database, the key cannot change
(see [The master key](#the-master-key)).

Its image is built from `packages/webrouter-gateway/Dockerfile`; [deploy/compose](../../deploy/compose/README.md) runs it on one host.

## MCP

The data listener serves MCP over streamable HTTP at `/mcp`, with the same virtual key in
`Authorization: Bearer <key>`. A `search`, `extract`, `answer` or browser call takes the same path as the matching
REST call: the key's grant, limits, budget hold and charge, so one call is billed once whichever way it
arrives.

- `tools/list` shows `search`, `extract` and `answer` for the methods the key's grant allows. It shows the
  `browser_*` tools when the grant allows [browser sessions](#browser-sessions), and `fetch_raw` beside any
  of these. A key that may call none sees no tool. `live_data` is REST only for
  now: it is not listed over MCP, and a call to it there is refused.
- Every `search`, `extract` and `answer` call runs as `auto`: the Gateway picks the vendor and falls back to
  the next one when it fails. The tools take no `provider`, `mode`, `provider_options`, `profile` or
  `prefer`. A `provider` that an older client still sends is ignored, and the result's `note` says so; the
  others are refused by name. REST still takes `provider`. The vendor that answered is in the result's
  `_meta["webrouter/provider"]`, not in the text the model reads.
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
  another replica, does not have them.
- A retry key goes in the call's `_meta.idempotency_key`, as `Idempotency-Key` does over REST. Of the browser
  tools, only `browser_open` uses it.
- A refusal (budget, rate limit, grant, bad arguments) comes back as a tool error whose text is the
  REST error body, with `details.retry_after` in seconds when waiting helps. A missing or wrong key
  gets the REST 401 before any MCP message is read. Each HTTP request is a POST of one JSON-RPC message
  within the REST body limit; batches are refused. A stop that cuts a call off answers the REST 503.
- The server's instructions and its `search` and `extract` descriptions ask an agent to prefer these tools
  over its built-in web search and fetch for public pages. An agent may still pick its own unless its
  settings turn them off (Codex: `web_search = "disabled"`; Claude Code: deny `WebSearch` and `WebFetch`).

The admin listener serves no MCP.

## Browser sessions

An agent can open a browser over MCP or [REST](#browser-sessions-over-rest), at a vendor or
[on your own hosts](#your-own-browsers), act on a page and close it. Sessions are off by default. To offer them,
turn them on and name `browser` among the allowed methods:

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
  max_sessions_per_key: 1
  max_minutes: 10
```

- **Permission is explicit.** With no `policy.default.methods`, a key may call every method except
  `browser`. Naming `browser` lets **every** data key of the Gateway open sessions: one key alone cannot be
  given or refused them. Each key's and team's budgets still limit what its sessions may cost.
- **The first usable vendor opens the session.** Only the three vendors above and `workers` are accepted. The
  Gateway takes the first one in `vendors` that the key's credential set holds, and tries no other when that open
  fails. `workers` is never passed over, so nothing listed after it is used, except to solve CAPTCHAs.
  With none of them, the tools are still listed and an open is refused.
- **The tools** are `browser_open`, `browser_goto`, `browser_snapshot`, `browser_click`, `browser_type`,
  `browser_press`, `browser_read`, `browser_screenshot`, `browser_status` and `browser_close`, and
  `browser_request_takeover` where [a person may take over](#letting-a-person-take-over).
  [Over REST](#browser-sessions-over-rest) each has a route. Profiles, proxies, stealth and vendor
  options are not offered. `browser_open` takes no arguments, and CAPTCHA solving is turned off at the vendor,
  unless you [offer it](#captcha-solving).
- **A session ends by itself** `max_minutes` after it opened, or after 5 minutes without an action. `max_minutes` is
  10 by default and at most 60. The vendor is sent it as its own limit too, and may refuse a session longer than your
  plan there allows. A session also ends if a budget hold of it is lost.
- **A session is billed by the minute**, rounded up, at the vendor's list price, or at [your
  own](#your-own-browsers) for a worker. `browser_open` holds the price of all `max_minutes` against the key's and
  the team's budgets, or of [the first 5](#your-own-browsers) on a worker, and is refused when they cannot cover it.
  The end of the session charges the minutes used and frees the rest.
- **A failed open or close at a vendor can cost all `max_minutes`.** That is the charge when an open times out or
  its answer is lost. So is it when the vendor does not confirm the end, since it may bill for them. The log
  then names the vendor. An open that the vendor clearly refuses, such as for a bad key or a rate limit, is
  charged nothing. If the store fails while a session is being settled, all that was held for it is charged later.
- **Actions are free** and count toward the key's rate limits. `browser_close` does not count, so a key over
  its limit can still end its session. A screenshot over 8 MB is refused, with a hint to take it without
  `full_page`.
- **`browser_status` is free too.** It tells whether a session is open or closing, who controls it, the most seconds it
  has left and its cost so far. It counts toward the rate limits, but does not keep an idle session open.
- **A page's text is cut at 160,000 characters**, so one large page cannot hold up other callers. The answer then
  says so, and over MCP `fetch_raw` returns the same cut text. A page of tens of megabytes still uses that much memory
  while it is read.
- **A session belongs to the key that opened it.** Any other key gets the answer an unknown id gets, unless it
  [may take the session over](#letting-a-person-take-over). No answer
  carries the vendor's session id or its connection and live-view URLs.
- **Private addresses are refused** unless `policy.default.allow_private_networks` is `true`. `file:` URLs
  are always refused. Domain rules are not enforced yet, so `up` refuses to start when sessions are on and
  `policy.default.domains` has a rule.
- **A session lives in the process that opened it.** With several replicas, route each key to one replica
  (sticky routing). Another replica answers as for an unknown id. After a crash, the vendor's or the worker's
  limit ends the session and the Gateway charges all that was held for it. A worker whose Gateway crashed can stay
  busy for up to `max_minutes`, longer than what was held, so keep that low when you have few workers. A normal stop
  closes every session and charges the minutes used. It waits 10 seconds for the vendors; a session still open then is
  charged as after a crash.
- **The session limits are per process too.** `max_sessions_per_key` is how many sessions one key may have at a time,
  1 by default. `max_sessions` caps all keys together, and holds even when it is the lower of the two. A key whose
  calls reach several replicas can have that many sessions on each.
  `max_sessions_per_team`, unset by default, caps the keys of one team together, in each process too. For now every
  key that `admin keys create` makes is in the same team, `default`.
- **A repeated retry key opens and charges no second session.** While the session it opened is open, the repeat gets
  that session. It gets a 409 while the first open still runs, after the session ended, on another replica, and when
  nobody knows whether the first open succeeded. A repeat that asks for a different `solve_captchas` gets a 422. The
  key works again when nothing was opened or charged.
- **A client that hangs up during an open** does not stop it: the session opens and is billed. Repeating the open
  with its retry key returns that session once it is open. Without one, a key at its session limit is refused with the
  ids of the sessions it has, so the client can use them or close one.

The Gateway itself runs no Chromium. For a vendor's session it must reach the vendor's browser host directly (see
[Outbound proxy and CA](#outbound-proxy-and-ca)).

### Browser sessions over REST

| Route | What it does |
|---|---|
| `POST /v1/browser/sessions` | Opens a session. Takes `Idempotency-Key`, and [`solve_captchas`](#captcha-solving) in an optional body. |
| `GET /v1/browser/sessions/{session_id}` | Its `state`, `control`, `seconds_left` and `cost_usd`. |
| `POST /v1/browser/sessions/{session_id}/{action}` | One action: `goto`, `snapshot`, `click`, `type`, `press`, `read` or `screenshot`. |
| `POST /v1/browser/sessions/{session_id}/request-takeover` | Asks for [a person to take over](#letting-a-person-take-over). |
| `GET /v1/browser/sessions` | The sessions this key [may take over](#letting-a-person-take-over), each with what its status tells. |
| `POST /v1/browser/sessions/{session_id}/live-view` | Makes a link to [the live view](#the-live-view): a `code`, and its `seconds_left`. |
| `POST /v1/browser/sessions/{session_id}/control` | Gives control to a person or back to the agent: `{"to": "person"}` or `{"to": "agent"}`. |
| `DELETE /v1/browser/sessions/{session_id}` | Ends the session and charges it. |

- An action takes the arguments of its MCP tool as a JSON body, without the `session_id`, which is in the path. The
  body may be empty when the action needs none. `GET /v1/openapi.json` lists the fields.
- The answer is one JSON object. A snapshot's page is in `tree`, a screenshot's image is base64 in `png`, and a read
  returns up to 160,000 characters of the page in `document`, which over MCP is cut to fit an agent's context.
- Only the open takes an `Idempotency-Key`. A repeated action runs again.
- A key without the `browser` grant, or a Gateway with sessions off, gets a 403 `method_not_allowed`. An unknown or
  ended session, and another key's, get a 400 `invalid_request`.

### Your own browsers

To open sessions on [browser workers](#the-browser-worker) you run, name `workers` among the vendors and say
where they are. [The Compose deployment](https://github.com/Nimbleway/webrouter/blob/main/deploy/compose/BROWSERS.md)
sets up two, with the proxy and the certificates they need.

```yaml
browser:
  enabled: true
  vendors: [workers]
  workers:
    addresses: [browser-worker-1, browser-worker-2]
    minute_usd: 0.002
```

- **Each worker takes one session**, then exits, and serves again once your container runtime restarts it. So
  there are at most as many sessions as addresses. Several replicas may share the same workers.
- **Each address must lead to one worker**, not to a load balancer: every call of a session goes to its address.
- **When none is free**, an open looks for one for 10 seconds, then is refused with `gateway_busy` and costs
  nothing. It can take a few seconds longer when a worker cannot be reached, and longer still when one accepts
  the call but its browser is slow to start. The Gateway's log says why each worker it asked did not take the
  session.
- **Many very short sessions in a row can leave no worker free**: Docker waits longer before each restart, up to a
  minute, when a container ran for less than 10 seconds.
- **You set the price.** `minute_usd` is what a minute counts against budgets, and must be above 0.
- **Minutes are held 5 at a time.** The next 5 are held 2 minutes before those held run out, up to `max_minutes`. When
  the budgets or the key's per-call cap refuse them, or the database does not answer, the session ends with the minutes
  it has. Until then every successful answer carries a note with the seconds left, and the Gateway keeps trying.
  Each block of up to 5 minutes counts as one charge in the usage report. Their spend events share one request id.
- **A lost worker loses its session.** Nothing is replayed. The minutes until its last answer are charged.
- **Private addresses are always refused**: `allow_private_networks` does not change what a worker opens.
- **Workers solve no CAPTCHAs.** A session that asks for it goes to a vendor that does, if you list one.
- **The connection is HTTPS with certificates on both sides.** `certificates` is the folder with the Gateway's
  `tls.crt` and `tls.key` and the `ca.crt` that signed the workers', `/run/webrouter-tls` by default. Each
  worker's certificate must carry the host name in `addresses`. `up` exits with code 2 when it cannot use
  the folder.
- **A key still needs a credential set**, even when `workers` is the only vendor.

### Letting a person take over

A session on your own workers is controlled by its agent, by a person or by nobody. The agent is paused while a person
has the page, and the person sees and drives it through a [live view](#the-live-view).

To allow it, list the ids of the keys that may pass control. A key's id is what `admin keys usage` prints. It is not
secret, and rotating the key keeps it:

```yaml
browser:
  takeover_keys: [abcdefghijkl]
```

- **The list is empty by default**, and then nobody can take a session over. A listed key may read and pass control of
  the sessions of other keys in its team, never of one it opened itself. Give it to your backend, not to an agent. A
  session of another team gets the answer an unknown id gets. Keys made with `admin keys create` all belong to
  one team.
- **The agent asks** with `browser_request_takeover`, and loses control at once. When no person has taken over after
  5 minutes, it gets control back and the status says `"takeover": "nobody_came"`.
- **A listed key gives control** with `POST .../control`, whether or not the agent asked. A person keeps it for 15
  minutes at most. After that nobody has control until a listed key passes it on.
- **While the agent is not in control, its calls are refused** with a 409 `person_in_control`, except to read the status
  and to close. No refused call runs later. Once it has control again, it must take a new snapshot.
- **An action still running gets 10 seconds to finish.** Then the page's loading and scripts are stopped, which can
  leave the page half-working. The agent's last action may still take effect just before the person gets control.
- **A page that does not stop is not handed over.** The call gets a 400 `invalid_request` and nobody has control. Try
  again, give control back to the agent, or close the session. If the page still does not stop, the agent gets an
  empty page. If the agent cannot reach the page at all then, its next action ends the session.
- **Control stays on the tab the session opened with**, also when the page has opened others. Another tab that
  is still busy after 2 seconds, or has a frame that is, is closed when control passes.
- **What a person types is masked for the agent** once it has control again. Fields the person typed in read
  `(hidden)` in snapshots and are left out of screenshots, whatever they hold later. So are other fields that hold the
  same text. Lines of 6 characters or more, and numbers of 3 digits or more however they are grouped, are also
  replaced with `(hidden)` in page text, HTML, titles, addresses and errors until the session ends, even where the
  page itself wrote the same. An element whose own text holds one is left out of screenshots. The worker remembers
  the last 500 fields and up to 20,000 characters, in memory only, and never logs them. This guards against showing
  the agent by accident what a person typed. It is no guarantee, and the agent goes on in the page as the person left
  it, signed in or not.
- **The session costs the same** whoever controls it, and still ends after `max_minutes`. The 5 minutes without an
  action do not run while a person is waited for or in control. When nobody is in control they do.

#### The live view

The person opens a link of yours, clicks **Start**, and has the agent's page in their own browser until they click
**Hand back**.

1. Your backend finds the sessions that wait for a person with `GET /v1/browser/sessions`: their `takeover` is
   `waiting`. Only a key in `takeover_keys` may, and never the agent's own key.
2. It makes a link with `POST .../live-view`, whether or not the agent asked, and gives the person
   `https://<your Gateway>/v1/browser/live-view#<code>`. A browser sends no server what follows the `#`.
3. The person clicks **Start**, which takes control, for 15 minutes at most.

- **Whoever opens the code first gets the page.** It needs no Gateway key. It works once, for 2 minutes, and a newer
  one ends it. Send it only to the person it is for.
- **The address above the picture is the real one** of the tab shown. The person should check it before they type a
  password: an agent that was misled can ask for a person on a fake login page. An address too long for the window is
  cut at the start of its host, so what is left names the site's owner.
- **The view follows new tabs**: it shows the one opened last, and the one before once that one closes. When several
  were open before the person came, it can begin on any of them. The person can close any but the agent's own. The
  agent keeps its own page.
- **Alerts and questions of a page appear in the viewer**, with the site of the tab that asks, which can be another than
  the one shown. A frame inside that tab can be of another site still. Until the person clicks into
  a question or presses Tab, it takes no key but Esc, which cancels it.
- **Not everything works**: passkeys, file uploads and sound do not. Dropdown lists look plainer than usual, and those
  of some pages, such as in a shadow root, do not show when open: the arrow keys choose in them all the same. A paste is
  cut after 100,000 characters.
- **Keys go to the page**, except F6, which leads to the viewer's own buttons, and those the person's browser keeps for
  itself, such as Ctrl+W.
- **No other site can show this page inside its own.**
- **A dropped connection opens again by itself**, and nobody has control meanwhile. A window closed or loaded
  anew needs a new link.
- **Pictures, typed text, codes and tokens are never logged or stored.** The log says who had control and when.
- **A proxy in front of the Gateway must pass WebSockets**, and with several replicas lead the person to the one that
  has the session. Use HTTPS: everything the person sees and types goes over this connection.

To build a page of your own instead, open a WebSocket at the same path. Browsers allow it from any site's page.

- **The first message** is `{"code": "..."}`, within 10 seconds. The answer holds a `token` and the `seconds_left` of
  the person's 15 minutes. When 100 connections have yet to send that message, a further one is refused.
- **The page then arrives** as JPEG images of the tab in front. Before the first one, and whenever one of them changes,
  a text tells `{"url", "width", "height", "tabs", "tab", "dialog"}`: how many tabs are open, a number for the one
  shown, which changes whenever another tab is and starts again with each connection, and a page's alert or question
  as `{"id", "url", "kind", "message", "text"}`, or `null`. The size is 0 until a tab's first picture, and what the
  person does meanwhile is dropped, but for `answer`, `close_tab` and `hand_back`.
- **The person acts** with JSON messages, with positions in the page's own pixels. All but `answer` and
  `hand_back` also name the `tab` the person saw, and are dropped when another is in front by then:

  | `type` | Its fields |
  |---|---|
  | `mouse` | `event` (`mouseMoved`, `mousePressed` or `mouseReleased`), `x`, `y`, `button`, `buttons`, `clicks`, `modifiers` |
  | `wheel` | `x`, `y`, `dx`, `dy`, `modifiers` |
  | `key` | `down`, `key`, `code`, `number` (its `keyCode`), `text`, `modifiers` |
  | `paste` | `text`, up to 100,000 characters |
  | `answer` | The dialog's `id`, `accept`, and the `text` for a prompt, up to 10,000 characters. Until then the view drops all but `close_tab` and `hand_back`. |
  | `close_tab` | None but `tab`. Closes the tab in front, unless it is the agent's own. |
  | `hand_back` | None. The agent has control again, unless someone has opened a newer link by then. |

  `modifiers` adds up 1 for Alt, 2 for Ctrl, 4 for Meta and 8 for Shift.
- **When the connection drops, nobody has control.** The same `token` opens the page again, as `{"token": "..."}`,
  until the 15 minutes are over, a newer link is opened, the agent has control again, or the session ends, which it
  does after 5 minutes with nobody in control and no action. Opened a second time, it ends the first view.
- **The close code says why a view ended**: 1000 the person handed the page back, 1003 they sent what is not text, 1008
  the code or token does not work, 1013 their connection took no picture for 20 seconds, 4001 the person no longer has
  the page, and 4002 the page did not stop for them. After 1013 and 4002 they can try again with the `token`. A message
  the page does not know also ends in 4001, and one over 1 MiB in 1009 or a dropped connection.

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

- **The agent asks per session**, with `solve_captchas: true` as an argument of `browser_open` or in the body of a
  REST open. Without a `captcha` section it is refused, and `browser_open` does not list it. No other permission is
  needed: every key that may open a session may ask.
- **The fee is flat, and charged even when no CAPTCHA appears** or one is not solved. `session_usd` is added to
  the minutes of each such session: to the hold when it opens and to the charge when it ends. An open that the
  vendor clearly refuses still costs nothing. The Gateway does not read what a vendor solved, so it cannot
  charge by the CAPTCHA.
- **Only Browserbase and Hyperbrowser solve**, on their paid plans; their price pages list no charge per solve.
  Your plan must include solving: on a free plan, Hyperbrowser refuses the open, which costs nothing.
  Steel bills each solve, so no hold could cover a session's worst case. Such a session passes Steel over, and is
  refused when the key can use neither of the others.
- **Such a session opens pages only on `sites`** and their subdomains; write an international name in its `xn--`
  form. A page elsewhere is refused, also when a click or a redirect leads there. Frames, scripts and images may
  come from any site, since CAPTCHAs do.
- **A redirect is caught only after the vendor's browser followed it.** The agent gets nothing from that page, but
  the vendor may have begun to solve a CAPTCHA on it. The session's tab leaves the page. A tab that opened there by
  itself is closed, at the next action at the latest.

## Keys

`webrouter-gateway admin bootstrap` prints the first admin key once. `webrouter-gateway admin keys create
NAME` makes a virtual key, with optional `--limit`/`--period` budgets and `--allow-cidr RANGE` (repeat it)
to accept calls only from those client ranges. A key's ranges cannot be changed: to change them, disable
the key and create a new key under a new name.

If the admin key is lost, `webrouter-gateway admin bootstrap --recover` mints another and lists the admin
key ids that still work; `webrouter-gateway admin revoke KEY_ID` retires the lost one for good. Each data
call is held and charged against its key's own budgets, so `keys usage` shows what the key spent
against each budget it has. On SQLite, `up` holds the database, so while it runs read the same numbers
from the admin API at `/admin/v1/keys/NAME/usage`. A key reads its own at `GET /v1/me`: its id, name, team
and owner, the methods and backends it may call, its per-call cap and the `unpriced` policy, and the same budget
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
team's days as CSV, by key owner, provider, method and outcome. Days are UTC and both dates are included.
On SQLite, stop the Gateway first: one process owns the database. Charges with no recorded team go to
stderr, with settled and unconfirmed amounts apart. An owner that a spreadsheet would run as a formula, such as
one that starts with `=`, is printed with a `'` in front.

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

- **Secrets are references, never values.** The database URL, the master key and every credential value
  is `env:NAME` (an environment variable) or `file:/absolute/path` (a file whose
  contents are the secret; one final line ending is dropped). A literal value there is refused, and an
  error never repeats it. A secret is used exactly as stored: one that starts or ends with whitespace is
  refused rather than trimmed. A credential's secret is read when a call needs it. As `up` starts, it
  prints a warning naming each unset or empty `env:` variable a credential uses, then serves anyway.
  Each call that uses a credential set holding that credential fails with a 503 until `up` restarts with
  the variable set.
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
(`max_concurrency`) and start per rolling minute (`rpm`). Each REST call takes its key and team
permits before it resolves a URL or calls a provider.

```yaml
limits:
  key:  { max_concurrency: 4, rpm: 60 }
  team: { max_concurrency: 16 }
  wait_seconds: 2
teams:
  - { id: research, limits: { max_concurrency: 32, rpm: 600 } }
```

- **Each process counts alone.** Counts live in one Gateway process's memory, so N replicas allow up
  to N times each limit, and a restart clears every count.
- **A team's own `limits` replace the whole team default.** A team that sets only `max_concurrency`
  has no `rpm`. A team `limits` that sets nothing, such as `{}` or `{rpm: null}`, keeps the default.
- **`wait_seconds` covers concurrency only.** A call at a concurrency cap waits up to that long (0 to
  60, default 0) for its key and team slots together. A call already over a rate is refused at once,
  and one whose rate filled while it waited is refused when its slots come free.
- **A refusal is a 429.** It carries the code `concurrency_limited` or `rate_limited`, the scope
  (`key` or `team`) and `retry_after` in whole seconds, which the `Retry-After` header repeats.

### Timeouts

With no `provider` named, the Gateway tries a key's vendors in order. The `timeouts` section says how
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
  for one the call names with `provider`. This is decided when the vendor starts: one that starts cooling
  down later does not extend its time. A few vendors check a limit only when their turn comes, such as the
  longest query Firecrawl and AgentCore take: the slow vendor before one is still cut off.
- **`call_seconds` bounds all of a call's vendors together.** It starts once the Gateway has priced the
  call and held its budget. A call that reaches it ends with `provider_error`. Each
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
traffic. It fails unless the key opens every `stored: true` credential.

If the key is lost, give each credential a `values:` reference again: the database keeps refusing any
other key.

## The browser worker

A second image runs Chromium for [browser sessions on your own hosts](#your-own-browsers). Build it from the
repository root:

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
| Seccomp profile | `packages/webrouter-gateway/browser-worker/seccomp.json`, which Chromium's sandbox needs. |
| Network | One that leads out only through the proxy. The proxy must refuse private addresses: the worker refuses those written in a URL, but cannot look up a name there. |
| Storage | A read-only root and a tmpfs on `/tmp`, so a restart leaves nothing of the last session. |

The worker exits with code 2, and says why, when:

- the proxy address or a certificate is missing or wrong;
- it can open 1.1.1.1, 8.8.8.8 or 2606:4700:4700::1111 on port 443 without the proxy;
- Chromium does not start with its sandbox on. The worker never turns the sandbox off.

When a session ends, the worker logs why, with the most memory and the processor time its container used.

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
