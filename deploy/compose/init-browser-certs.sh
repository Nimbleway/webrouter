#!/usr/bin/env bash
# Write the certificates the Gateway and its browser workers know each other by into ./secrets, once.
# A worker's certificate can only serve and the Gateway's can only call, so one worker cannot command another.
# After adding a worker to compose.browser.yaml, name it here: ./init-browser-certs.sh browser-worker-3
set -euo pipefail
cd "$(dirname "$0")"

umask 077
mkdir -p secrets
chmod 0700 secrets
cd secrets

# The CA signs these certificates only, and no container gets its key.
if [[ ! -s browser-ca.key || ! -s browser-ca.crt ]]; then
  if compgen -G '*/tls.crt' >/dev/null; then
    echo "secrets/browser-ca.key or browser-ca.crt is missing, and a new pair would not match the certificates" \
      "already in secrets/. Restore it, or delete secrets/gateway and secrets/browser-worker-* to replace them all." >&2
    exit 1
  fi
  openssl req -x509 -newkey rsa:2048 -nodes -sha256 -days 3650 -keyout browser-ca.key -out browser-ca.crt -config <(
    printf '%s\n' '[req]' 'distinguished_name = name' 'x509_extensions = ca' 'prompt = no' \
      '[name]' 'CN = WebRouter browser CA' '[ca]' 'basicConstraints = critical, CA:true' \
      'keyUsage = critical, keyCertSign' 'subjectKeyIdentifier = hash'
  )
fi

certificate() {  # $1: folder and host name, $2: what it may do
  [[ ! -s "$1/tls.crt" ]] || return 0
  mkdir -p "$1"
  openssl req -new -newkey rsa:2048 -nodes -subj "/CN=$1" -keyout "$1/tls.key" -out "$1/tls.csr"
  openssl x509 -req -sha256 -days 3650 -in "$1/tls.csr" -CA browser-ca.crt -CAkey browser-ca.key \
    -set_serial "0x$(openssl rand -hex 16)" -out "$1/tls.new" -extfile <(
      printf '%s\n' "subjectAltName = DNS:$1" "extendedKeyUsage = $2" 'authorityKeyIdentifier = keyid'
    )
  cp browser-ca.crt "$1/ca.crt"
  rm "$1/tls.csr"
  # Readable to the containers' own user; `secrets` keeps other host users out.
  chmod 0755 "$1"
  chmod 0644 "$1"/*
  mv "$1/tls.new" "$1/tls.crt"  # last, so that an interrupted run is done again
}

certificate gateway clientAuth
for worker in browser-worker-1 browser-worker-2 "$@"; do
  certificate "$worker" serverAuth
done
echo "certificates written to $(pwd)"
