#!/usr/bin/env bash
# Write the PostgreSQL password and the Gateway's database URL into ./secrets, once.
# An existing secret is kept: the database volume was initialised with it.
set -euo pipefail
cd "$(dirname "$0")"

umask 077
mkdir -p secrets
chmod 0700 secrets

if [[ ! -s secrets/postgres_password ]]; then
  # Hex, so the password needs no escaping inside a URL.
  openssl rand -hex 24 > secrets/postgres_password
fi
password="$(cat secrets/postgres_password)"
printf 'postgresql://gateway:%s@postgres:5432/gateway\n' "$password" > secrets/database_url

# The folder keeps other host users out. The files are readable inside it because Compose bind-mounts
# them as they are, and the containers read them as their own users (postgres, uid 10001).
chmod 0644 secrets/postgres_password secrets/database_url
echo "secrets written to $(pwd)/secrets"
