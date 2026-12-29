# WebRouter Gateway on AWS ECS Fargate, with OpenTofu or Terraform

The self-hosted Gateway as one Fargate task behind an HTTPS load balancer, with PostgreSQL on RDS.
Copy this folder and change it. **This example has not been run on AWS.** It was checked offline
with OpenTofu 1.13.12 and a mocked AWS provider, not with Terraform.

```
internet ──443──▶ load balancer ──▶ task :4000 (data)                              ──▶ RDS PostgreSQL
                      (TLS)              127.0.0.1:4001 (admin, inside the task only)
```

| File | What it holds |
| --- | --- |
| `gateway.yaml`, `Dockerfile` | The Gateway's configuration, and the image that carries it. |
| `variables.tf` | What you bring: an image, subnets, a certificate and secrets. |
| `network.tf` | The load balancer and the security groups. |
| `database.tf` | The database, and the secret that holds its URL. |
| `service.tf` | The roles, the task and the service. |

## Before you start

You need:

- OpenTofu or Terraform 1.11 or later, the AWS CLI with the
  [Session Manager plugin](https://docs.aws.amazon.com/systems-manager/latest/userguide/session-manager-working-with-install-plugin.html),
  and Docker. Sign the AWS CLI in and set `AWS_REGION`: `tofu` uses the same login and region.
- A VPC with two public and two private subnets, each pair in different zones. The private ones need a
  NAT route out, for the image, the logs and vendor calls.
- A domain name, and an issued ACM certificate for it in the same region.
- An ECR repository.

The load balancer, the task, the database and the secrets all cost money while they exist.

## Run it

1. Create the two secrets that this example reads but does not make. A file that only you can read passes each
   value, so none is in a command's arguments. The file goes away at the end, also when you press Ctrl-C or
   close the terminal. Each `aws` command prints an ARN:

   ```bash
   (
     file=$(mktemp) && trap 'rm -f "$file"' EXIT && trap 'exit 1' HUP INT TERM &&
       key=$(openssl rand -base64 32) && printf '%s' "$key" > "$file" &&
       aws secretsmanager create-secret --name webrouter-gateway-master-key \
         --secret-string "file://$file" --query ARN --output text
   )
   (
     file=$(mktemp) && trap 'rm -f "$file"' EXIT && trap 'exit 1' HUP INT TERM &&
       password=$(openssl rand -hex 24) && printf '%s' "$password" > "$file" &&
       aws secretsmanager create-secret --name webrouter-gateway-database-password \
         --secret-string "file://$file" --query ARN --output text
   )
   ```

   Keep the master key for as long as the database. Once it encrypts credentials, the Gateway refuses any
   other key, unless you [change the master key](#change-the-master-key).
2. Create a secret for each vendor key. `gateway.yaml` starts with one, for Exa. This waits for you to paste
   the key and press Enter. It does not show the key, and your shell history does not keep it:

   ```bash
   (
     file=$(mktemp) && trap 'rm -f "$file"' EXIT && trap 'exit 1' HUP INT TERM &&
       read -rs key && printf '%s' "$key" > "$file" &&
       aws secretsmanager create-secret --name exa-api-key \
         --secret-string "file://$file" --query ARN --output text
   )
   ```

3. Build the Gateway's image from the root of this repository:

   ```bash
   docker build --platform linux/amd64 -f packages/webrouter-gateway/Dockerfile -t webrouter-gateway:local .
   ```

   Then, from your copy of this folder, add its `gateway.yaml` and push the result to ECR:

   ```bash
   aws ecr get-login-password | docker login --username AWS --password-stdin <account>.dkr.ecr.<region>.amazonaws.com
   docker build --platform linux/amd64 -t <ECR repository>:<tag> .
   docker push <ECR repository>:<tag>
   ```

4. Write `terraform.tfvars` in the same folder:

   ```hcl
   image                        = "<ECR repository>:<tag>"
   public_subnet_ids            = ["subnet-…", "subnet-…"]
   private_subnet_ids           = ["subnet-…", "subnet-…"]
   certificate_arn              = "arn:aws:acm:…"
   master_key_secret_arn        = "arn:aws:secretsmanager:…"
   database_password_secret_arn = "arn:aws:secretsmanager:…"
   vendor_secret_arns           = { EXA_API_KEY = "arn:aws:secretsmanager:…" }
   ```

5. Run `tofu init`, then `tofu apply`. It returns once the Gateway is healthy. With Terraform, type
   `terraform` in place of `tofu`. Commit the `.terraform.lock.hcl` that `init` writes to your copy.
6. Point your domain at the `load_balancer_dns_name` it prints. Then
   `curl https://<your domain>/readyz` answers `{"status": "ready"}`.

## Make a first call

The admin listener is on the task's own loopback, so no network reaches it. ECS Exec runs the admin
commands inside the container:

```bash
task=$(aws ecs list-tasks --cluster webrouter-gateway --service-name gateway --query 'taskArns[0]' --output text)
aws ecs execute-command --cluster webrouter-gateway --task "$task" --container gateway --interactive \
  --command "/app/.venv/bin/webrouter-gateway admin keys create first-key --limit 1 --period day"
```

The second command prints the virtual key once. The next one waits for you to paste it and press Enter, then
searches, which bills your Exa key:

```bash
read -rs key && printf 'Authorization: Bearer %s' "$key" | curl https://<your domain>/v1/search -H @- \
  -H 'content-type: application/json' -d '{"query": "hello"}'; unset key
```

## Who may open the admin shell

ECS Exec gives a root shell in the container that holds the master key, the database URL and the vendor
keys. Give the IAM permission `ecs:ExecuteCommand` on this cluster and its tasks only to people who may
read those secrets. Deny everyone `ssm:StartSession` on ECS tasks, because it opens the same shell
([AWS's policy examples](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/ecs-exec.html)).

After setup, set `admin_shell = false` and apply. That starts a new task without the shell and takes the
permission away from the task's role. To manage keys again, set it back to `true` and apply.

The cluster does not record what a session prints, because the admin commands print keys.

## Secrets and the state file

The example passes the database password through write-only arguments, so the password and the database URL
are in no plan or state file. The example never reads the master key or the vendor keys, only
their ARNs. The state still describes your network and names every secret, so keep it private.

A secret encrypted with your own KMS key also needs `kms:Decrypt` in the `secrets` policy in `service.tf`.

A task reads its secrets only when it starts. After you change a vendor key, start a new task:

```bash
aws ecs update-service --cluster webrouter-gateway --service gateway --force-new-deployment
```

To change the database password, put the new one in its secret. Then raise both `_wo_version` numbers in
`database.tf`, apply, and start a new task. New database connections fail in between.

After a restore, raise neither number, because OpenTofu still manages the old instance. Change the password on
the restored instance itself, and replace only the password inside the database URL secret by hand. Then start
a new task.

## Change the master key

The [Gateway's README](https://github.com/Nimbleway/webrouter/blob/main/packages/webrouter-gateway/README.md#rotate-the-master-key)
explains the change. On ECS:

1. Create a secret for the new key with the first `( … )` block from [Run it](#run-it), under a new name.
   Keep the old secret.
2. In `terraform.tfvars`, set `master_key_secret_arn` to the new ARN, add the old one to `vendor_secret_arns`
   as `OLD_MASTER_KEY`, and set `admin_shell = true`. Add this to `gateway.yaml`:

   ```yaml
   secrets:
     previous_master_key: env:OLD_MASTER_KEY
   ```

3. Save the old task's ARN with the `task=…` command from [Make a first call](#make-a-first-call).
   `gateway.yaml` is in the image, so build and push a new tag, set `image` to it and apply. The old task has
   only the old key, so wait for it to stop:
   `aws ecs wait tasks-stopped --cluster webrouter-gateway --tasks "$task"`. With more tasks, save and wait
   for every ARN.
4. Run the `task=…` command again to get the new task, then move the stored credentials to the new key:

   ```bash
   aws ecs execute-command --cluster webrouter-gateway --task "$task" --container gateway --interactive \
     --command "/app/.venv/bin/webrouter-gateway rotate-master-key"
   ```

5. Wait as long as the Gateway's README says, at least 24 hours. Then do step 4 again. Go on only if it says
   that the database already uses the key, or holds no encrypted credential. With the old key gone, a task
   cannot start on credentials that still need it.
6. Remove `OLD_MASTER_KEY` and the lines in `gateway.yaml`, build and push another tag, and apply. Get the new
   task as in step 4, and run `check-credentials` in place of `rotate-master-key`. Then set
   `admin_shell = false` and apply.

Keep the old secret for as long as you keep a backup from before the change. The new key alone does not open
such a backup: when you restore one, do steps 2 to 6 again with the same two keys.

## Run it day to day

- **Background work.** The Gateway settles unfinished calls from a worker inside its own process. This
  service keeps one task running with no traffic, so the worker keeps running too.
- **More tasks.** Rate and concurrency limits, and `fetch_raw` handles, are kept by each process. With
  `desired_count = 2`, a caller gets up to twice each limit, and a handle works only on the task that made
  it. `migrate` is safe to run in several tasks at once.
- **Long calls.** The load balancer waits 360 seconds for an answer. If you raise `timeouts.call_seconds` or
  set `limits.wait_seconds`, keep their sum under 600. Then set `longest_call_seconds` in `network.tf` at
  least 10 seconds above that sum, and below 620. A `live_data` run can last longer than that: the caller
  then gets a 504, and the run is still charged.
  [Proxies in front](https://github.com/Nimbleway/webrouter/blob/main/packages/webrouter-gateway/README.md#proxies-in-front)
  says why.
- **Metrics.** `/metrics` is on the admin listener only, so nothing outside the task reaches it. It is off until
  you [set a scrape token](https://github.com/Nimbleway/webrouter/blob/main/packages/webrouter-gateway/README.md#health-readiness-and-metrics).
- **Configuration.** `gateway.yaml` is in the image. After an edit, build and push a new tag, set `image`
  to it and apply.
- **Upgrade.** Take a snapshot with `aws rds create-db-snapshot`, which needs `--db-instance-identifier` and
  `--db-snapshot-identifier`. Wait until it is `available`, then build and apply a new tag in the same way.
  `migrate` updates the schema before the new Gateway starts, and the old task serves until then.
  If the new task keeps failing, ECS goes back to the old one. The `/webrouter-gateway` log group says why.
- **Upgrade with a full stop.** Some changes need every older Gateway stopped before `migrate` runs. The
  [Gateway's README](https://github.com/Nimbleway/webrouter/blob/main/packages/webrouter-gateway/README.md#usage) says so for
  the one that added lifetime budgets.
  1. Push the new tag. Save the old task's ARN with the `task=…` command from
     [Make a first call](#make-a-first-call).
  2. Set `desired_count = 0` in `service.tf` and apply. The old task can still serve for about 6 minutes.
     Wait for it with `aws ecs wait tasks-stopped --cluster webrouter-gateway --tasks "$task"`.
     With more tasks, save and wait for every ARN.
  3. Take the snapshot and wait until it is `available`.
  4. Set `desired_count` back to 1 together with the new tag, set `rollback = false` so that ECS cannot
     restart the old task, and apply. Once the new task is healthy, set `rollback` back to `true` and apply.
- **Backup.** RDS keeps seven days of backups. A restore creates a new database instance. Give it this
  example's subnet group and security group, and the current database password. In the database URL secret,
  replace only the address inside the URL. Then start a new task, with both keys if the backup is from before
  you [changed the master key](#change-the-master-key). OpenTofu still manages the old instance, so raising
  `secret_string_wo_version` would write the old address back.
- **Teardown.** If you restored a backup, delete the restored database first. It uses this example's subnet group
  and security group, so AWS refuses to delete those while it exists. Then set `deletion_protection = false` in
  `database.tf` and apply, and run `tofu destroy`.
  It leaves a final snapshot, your own secrets and the ECR images, which still cost money. Before
  you destroy a second copy, delete that snapshot, or change `final_snapshot_identifier` in `database.tf`
  and apply. Otherwise the teardown fails, because the snapshot's name is taken.

## Check it

These need no AWS account and create nothing. `init` downloads the AWS provider:

```bash
tofu init -backend=false
tofu fmt -check -recursive
tofu validate
tofu test
```
