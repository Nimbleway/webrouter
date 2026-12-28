# WebRouter Gateway on Google Cloud Run, with OpenTofu or Terraform

The self-hosted Gateway as one Cloud Run instance, with PostgreSQL on Cloud SQL. Copy this folder and
change it. **This example has not been run on Google Cloud.** It was checked offline with OpenTofu 1.13.12
and a mocked Google provider, not with Terraform.

```
internet ──443──▶ Cloud Run ──▶ instance :4000 (data)            ──socket──▶ Cloud SQL
                    (TLS)                127.0.0.1:4001 (admin, unreachable)     ▲
                                 your machine ──Cloud SQL Auth Proxy, IAM────────┘
```

| File | What it holds |
| --- | --- |
| `gateway.yaml` | The Gateway's configuration. |
| `variables.tf` | What you bring: a project, a region, an image and secrets. |
| `database.tf` | The database, and the secret that holds its URL. |
| `service.tf` | The service, its account and what that account may read. |

## What does not work here

- **Keys limited to client addresses.** Google does not document which address Cloud Run connects from, so
  this example trusts none. A key made with `--allow-cidr` is refused on every call. Other keys work.
- **The admin API and `/metrics`.** Both are on the admin listener only. It stays on the instance's own
  loopback, which nothing in this example reaches. You manage keys from your own machine, as shown below.
  `/metrics` is also off until you
  [set a scrape token](https://github.com/Nimbleway/webrouter/blob/main/packages/webrouter-gateway/README.md#health-readiness-and-metrics).
- **A clean stop during long calls.** The Gateway wants a little over 20 seconds to stop, and
  [Cloud Run gives it 10](https://docs.cloud.google.com/run/docs/container-contract). Google may also restart
  an instance at any time. Calls still open are then lost, and the Gateway charges each at its estimate about
  12 minutes later.

If you need any of these, use another host.

## Before you start

You need:

- OpenTofu or Terraform 1.11 or later, the gcloud CLI, Docker, [uv](https://docs.astral.sh/uv/), and the
  [Cloud SQL Auth Proxy](https://docs.cloud.google.com/sql/docs/postgres/connect-auth-proxy).
- A Google Cloud project with billing on. Use a project of its own, because the service's database role covers
  every Cloud SQL instance in the project. Run `gcloud config set project <project>` first, so the commands
  below work in that project and the second login can save it as the one to use for quota. Then sign in with
  `gcloud auth login` and `gcloud auth application-default login`. `tofu` and the proxy use the second one.
- These APIs, and an Artifact Registry repository for Docker images:

  ```bash
  gcloud services enable run.googleapis.com sqladmin.googleapis.com secretmanager.googleapis.com \
    artifactregistry.googleapis.com iam.googleapis.com cloudresourcemanager.googleapis.com
  gcloud artifacts repositories create webrouter --repository-format docker --location <region>
  ```

The instance and the database run all the time, so they cost money with no traffic too.

## Run it

1. Create the two secrets that this example reads but does not make:

   ```bash
   key=$(openssl rand -base64 32) && printf '%s' "$key" |
     gcloud secrets create webrouter-gateway-master-key --data-file=-; unset key
   password=$(openssl rand -hex 24) && printf '%s' "$password" |
     gcloud secrets create webrouter-gateway-database-password --data-file=-; unset password
   ```

   Keep the master key for as long as the database. Once it encrypts credentials, the Gateway refuses any
   other key, unless you [change the master key](#change-the-master-key).
2. Create a secret for each vendor key. `gateway.yaml` starts with one, for Exa. This command waits for you to
   paste the key and press Enter. It does not show the key, and your shell history does not keep it:

   ```bash
   read -rs key && printf '%s' "$key" | gcloud secrets create exa-api-key --data-file=-; unset key
   ```

3. Build the Gateway's image from the root of this repository and push it:

   ```bash
   gcloud auth configure-docker <region>-docker.pkg.dev
   docker build --platform linux/amd64 -f packages/webrouter-gateway/Dockerfile \
     -t <region>-docker.pkg.dev/<project>/webrouter/webrouter-gateway:<tag> .
   docker push <region>-docker.pkg.dev/<project>/webrouter/webrouter-gateway:<tag>
   ```

4. Write `terraform.tfvars` in your copy of this folder:

   ```hcl
   project        = "<project>"
   region         = "<region>"
   image          = "<region>-docker.pkg.dev/<project>/webrouter/webrouter-gateway:<tag>"
   vendor_secrets = { EXA_API_KEY = { secret = "exa-api-key" } }
   ```

5. Run `tofu init`, then `tofu apply`. With Terraform, type `terraform` in place of `tofu`. Commit the
   `.terraform.lock.hcl` that `init` writes to your copy. `apply` prints the service's `url` and the
   `database_connection_name`. If it stops on a permission error, wait a few minutes and apply again:
   [new access can take that long to work](https://docs.cloud.google.com/iam/docs/access-change-propagation).

## Make a first call

The admin commands work on the database, so run them on your machine through the Auth Proxy. It needs the
Cloud SQL Client role. In one terminal:

```bash
cloud-sql-proxy --port 5433 <database_connection_name>
```

In another, from the root of this repository. Always pass your `gateway.yaml`: it sets the time zone in which
budget days start.

```bash
password=$(gcloud secrets versions access latest --secret webrouter-gateway-database-password)
WEB_ROUTER_GATEWAY_DATABASE_URL="postgresql://gateway:$password@127.0.0.1:5433/gateway" \
  uv run --package webrouter-gateway webrouter-gateway --config <your copy>/gateway.yaml \
  admin keys create first-key --limit 1 --period day; unset password
```

The second command prints the virtual key once. The next one waits for you to paste it and press Enter, then
searches, which bills your Exa key:

```bash
read -rs key && printf 'Authorization: Bearer %s' "$key" | curl <url>/v1/search -H @- \
  -H 'content-type: application/json' -d '{"query": "hello"}'; unset key
```

Do not test with `/readyz` from outside: Cloud Run
[keeps some paths that end in `z`](https://docs.cloud.google.com/run/docs/known-issues) for itself.

Anyone who has the Cloud SQL Client role and can read the password can make keys. The secret you made and the
`webrouter-gateway-database-url` secret both hold it. Give the role and these secrets only to the people who
manage the Gateway.

## Secrets and the state file

The example passes the database password through write-only arguments, so the password and the database URL
are in no plan or state file. The example never reads the master key or the vendor keys, only their names.
`gateway.yaml` is in the state, so name secrets in it and never write one there.

An instance reads its secrets when it starts. To change a vendor key, add a version to its secret, set
`version` for it in `vendor_secrets` and apply. To change the database password, add a version to its secret,
raise both `_wo_version` numbers in `database.tf` and apply. New database connections fail in between.

## Change the master key

The [Gateway's README](https://github.com/Nimbleway/webrouter/blob/main/packages/webrouter-gateway/README.md#rotate-the-master-key)
explains the change. On Cloud Run:

1. Create a secret for the new key:

   ```bash
   key=$(openssl rand -base64 32) && printf '%s' "$key" |
     gcloud secrets create webrouter-gateway-master-key-2 --data-file=-; unset key
   ```

   A new version of the first secret changes nothing, because `service.tf` reads version 1.
2. In `terraform.tfvars`, set `master_key_secret = "webrouter-gateway-master-key-2"`, and add
   `OLD_MASTER_KEY = { secret = "webrouter-gateway-master-key" }` to `vendor_secrets`. Add this to
   `gateway.yaml`, then apply. It needs no new image:

   ```yaml
   secrets:
     previous_master_key: env:OLD_MASTER_KEY
   ```

   After a permission error, wait a few minutes and apply again, as in [Run it](#run-it). Before step 3, check in
   the Google Cloud console that the newest revision is serving. If it is not, and `apply` finds nothing to
   change, run `tofu apply -replace=google_cloud_run_v2_service.this`. Callers get errors until that is done.

3. The old instance has only the old key, and its open calls can run for as long as `timeout` in `service.tf`.
   Wait that long. Then start the Auth Proxy as in [Make a first call](#make-a-first-call), and move the stored
   credentials to the new key from the root of this repository:

   ```bash
   password=$(gcloud secrets versions access latest --secret webrouter-gateway-database-password)
   WEB_ROUTER_GATEWAY_DATABASE_URL="postgresql://gateway:$password@127.0.0.1:5433/gateway" \
     WEB_ROUTER_GATEWAY_MASTER_KEY=$(gcloud secrets versions access 1 --secret webrouter-gateway-master-key-2) \
     OLD_MASTER_KEY=$(gcloud secrets versions access 1 --secret webrouter-gateway-master-key) \
     uv run --package webrouter-gateway webrouter-gateway --config <your copy>/gateway.yaml \
     rotate-master-key; unset password
   ```

   If a call that needs a stored credential gets a 503 just after this, the old instance may still be serving.
   Try again once it has stopped.

4. Wait at least two days. The Gateway's README counts 24 hours from when the old instance stops, and that can
   be some time after its last call. Then remove `OLD_MASTER_KEY` and the lines in `gateway.yaml`. Run the same
   command without its `OLD_MASTER_KEY` line, and with `check-credentials` in place of `rotate-master-key`.
   Apply only if it says that the key opens every stored credential, or that nothing was checked. With the old
   key gone, an instance cannot start on credentials that still need it. `apply` also removes the access to
   the old secret. If it fails partway, the running instance serves but cannot restart, so fix the cause and
   apply again at once. Once the old key is gone, a retry of a call whose outcome is uncertain gets a 503.

Keep the old secret for as long as you keep a backup from before the change. The new key alone does
not open such a backup: when you restore one, do steps 2 to 4 again with the same two keys.

## Run it day to day

- **Background work.** The Gateway settles unfinished calls from a worker inside its own process. One
  instance always runs with its CPU on, so the worker runs with no traffic too.
- **Load.** The instance takes up to 80 open requests at once,
  [Cloud Run's default for one CPU](https://docs.cloud.google.com/run/docs/about-concurrency). More requests
  wait briefly, then get a 429 from Cloud Run.
- **More instances.** Rate and concurrency limits, and `fetch_raw` handles, are kept by each process. With
  more than one instance, a caller gets up to that many times each limit, and a handle works only on the
  instance that made it. Cloud Run can also briefly run a second one, such as during a deployment.
- **Long calls.** Cloud Run waits 360 seconds for an answer. If you raise `timeouts.call_seconds` or set
  `limits.wait_seconds`, keep `timeout` in `service.tf` at least 10 seconds above their sum. A `live_data`
  run can last longer: the caller then gets a 504, and the run is still charged.
- **Configuration.** Edit `gateway.yaml` and apply. That starts a new revision.
- **Upgrade.** Take a backup with `gcloud sql backups create --instance webrouter-gateway`, push a new tag,
  set `image` to it and apply. The new instance updates the schema before it starts, and the old one can
  still serve during that and for a short time after.
- **Upgrade with a full stop.** Some changes need every older Gateway stopped before `migrate` runs. The
  [Gateway's README](https://github.com/Nimbleway/webrouter/blob/main/packages/webrouter-gateway/README.md#usage) says so for
  the one that added lifetime budgets. Push the new tag, then stop the service:

  ```bash
  gcloud run services update webrouter-gateway --region <region> --scaling=0
  ```

  Open calls can run for as long as `timeout` in `service.tf`, and the instance can stay up after them. In
  the Google Cloud console, wait until the service's Metrics tab shows a container instance count of 0, both
  active and idle. It lags by up to 3 minutes. Then take the backup as above. Run
  `tofu destroy -target=google_cloud_run_v2_service.this`, so that Cloud Run cannot start the old version
  again. Then set `image` to the new tag and apply. The service
  [keeps its URL](https://docs.cloud.google.com/run/docs/managing/services), and callers get errors until it
  is back.
- **Backup.** Cloud SQL makes a backup every day. A restore replaces the whole database. First follow the
  full stop above, up to and including `tofu destroy -target`. Then restore the backup and apply, with both
  keys if the backup is from before you [changed the master key](#change-the-master-key). The new instance
  updates the schema before it starts. If the database password has changed since that backup, set the current
  one on the database user before you apply. Then run `check-credentials` with the command in step 3 of
  the key change, and with the keys that the new instance has.
- **Teardown.** Set `deletion_protection = false` in `database.tf` and apply, then run `tofu destroy`. It
  deletes the daily backups and the ones you took, too. It leaves a final backup for 30 days, your own secrets
  and the images, which still cost money.

## Check it

These need no Google Cloud account and create nothing. `init` downloads the Google provider:

```bash
tofu init -backend=false
tofu fmt -check -recursive
tofu validate
tofu test
```
