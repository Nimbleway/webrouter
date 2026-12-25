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

if [[ ! -s browser-ca.key ]]; then  # signs these certificates only, and no container gets it
  openssl req -x509 -newkey rsa:2048 -nodes -sha256 -days 3650 -keyout browser-ca.key -out browser-ca.crt -config <(
    printf '%s\n' '[req]' 'distinguished_name = name' 'x509_extensions = ca' 'prompt = no' \
      '[name]' 'CN = WebRouter browser CA' '[ca]' 'basicConstraints = critical, CA:true' \
      'keyUsage = critical, keyCertSign' 'subjectKeyIdentifier = hash'
  ) 2>/dev/null
fi

certificate() {  # $1: folder and host name, $2: what it may do
  [[ ! -s "$1/tls.crt" ]] || return 0
  mkdir -p "$1"
  openssl req -new -newkey rsa:2048 -nodes -subj "/CN=$1" -keyout "$1/tls.key" -out "$1/tls.csr" 2>/dev/null
  openssl x509 -req -sha256 -days 3650 -in "$1/tls.csr" -CA browser-ca.crt -CAkey browser-ca.key \
    -set_serial "0x$(openssl rand -hex 16)" -out "$1/tls.crt" -extfile <(
      printf '%s\n' "subjectAltName = DNS:$1" "extendedKeyUsage = $2" 'authorityKeyIdentifier = keyid'
    ) 2>/dev/null
  cp browser-ca.crt "$1/ca.crt"
  rm "$1/tls.csr"
  # Readable to the containers' own user; `secrets` keeps other host users out.
  chmod 0755 "$1"
  chmod 0644 "$1"/*
}

certificate gateway clientAuth
for worker in browser-worker-1 browser-worker-2 "$@"; do
  certificate "$worker" serverAuth
done
echo "certificates written to $(pwd)"
