# Local browsers

`compose.browser.yaml` adds browser workers to [this deployment](README.md), and a proxy that is their only
way out. It is off unless you name it.

## Run it

Do "Run it" in [the deployment's README](README.md) first. The first start builds the worker's image, about 1.8 GB.

```bash
./init-browser-certs.sh
export COMPOSE_FILE=compose.yaml:compose.browser.yaml
export WEB_ROUTER_BROWSER_HOST_ADDRESS='<your public IPv4 address>'
docker compose up -d --wait
```

Set both variables in every shell that runs `docker compose`, or put them in the `.env` file.

The address is the one the internet reaches this host at; behind NAT, that is the router's public address. It
must be IPv4: an IPv6 one starts without an error and leaves your IPv4 ports open to pages. After you change
it, read `docker compose logs browser-egress`. With a malformed address the proxy keeps restarting and no page
loads, but `up --wait` may still succeed.

Then have the Gateway use them: in `gateway.yaml`, allow `browser` and name the workers, at a price per minute
you choose. A key opens sessions only when it has a credential set, even when `workers` is the only vendor, so
the file must hold one too. The set here is the one from
[Make a first call](README.md#make-a-first-call): keep yours if you already have one.

```yaml
credentials:
  - { id: exa-main, vendor: exa, values: { api_key: env:EXA_API_KEY } }
credential_sets:
  - { id: default, members: [exa-main] }
policy:
  default: { methods: [search, extract, answer, browser] }
browser:
  enabled: true
  vendors: [workers]
  workers: { addresses: [browser-worker-1, browser-worker-2], minute_usd: 0.002 }
```

Add `EXA_API_KEY` to `gateway.env` as described there. Then load both files:
`docker compose up -d --wait && docker compose restart gateway`.
[Your own browsers](../../packages/webrouter-gateway/README.md#your-own-browsers) describes the browser settings.

To turn the browsers off, set `COMPOSE_FILE` back to `compose.yaml` and run
`docker compose up -d --wait --remove-orphans`.

It needs Docker Engine 26.0 or newer, and Linux containers with the kernel's `macvlan` module, which rootless
Docker does not offer. The workers' networks exist only inside the host, so nothing changes on your own network.

## What keeps a page in

- Each worker is on a network of its own, with the proxy and the Gateway. That network has no route out and
  no outside DNS, and the host is not on it. Another worker, PostgreSQL and Caddy are out of reach.
- `browser-egress` is [Smokescreen](https://github.com/stripe/smokescreen). It resolves each name itself and
  connects only to the address it checked. It refuses private, loopback, link-local and other special ranges.
- An `http://` page the proxy refuses, or one with an `http://` frame it refuses, is not shown: the session
  gets a fixed message.
- It also refuses `WEB_ROUTER_BROWSER_HOST_ADDRESS`. Without that, a page could open every port this host
  has open, from inside your firewall. If the host has more public addresses, or your internal network uses
  public ones, add a `--deny-range` for each to `browser-egress` in `compose.browser.yaml`.
- `gateway.yaml` must keep `server.data.host: gateway-edge`. With another value the Gateway stops and names
  the setting, because workers could then reach its data listener. Correct the file, not the variable.

What it does not do:

- The proxy allows every port of a public address. Chromium itself blocks some, such as 25, but code that
  takes over the browser is not held to that. Block what you don't want on your firewall.
- A page can keep every processor of this host busy. To cap a worker, add `cpus` to it in
  `compose.browser.yaml`.
- Whoever uses a session can learn addresses from your internal DNS.

## Logs and certificates

The proxy logs each connection, with the host name the worker asked for and never the path: `docker compose logs browser-egress`.

`init-browser-certs.sh` writes the certificates into `secrets/` and keeps existing ones. All of them, also
those added later, expire ten years after the first run. The key that signs them, `secrets/browser-ca.key`,
is mounted in no container.

## Check it

```bash
WEB_ROUTER_GATEWAY_MASTER_KEY=$(openssl rand -base64 32) ./browser-check.sh
```

It tries the ways out from inside a worker, and from a page in its browser, on a throwaway project. It needs
internet access. Stop a running deployment on the same host first. Its two `:browser-check` images and
`secrets/` stay behind.
