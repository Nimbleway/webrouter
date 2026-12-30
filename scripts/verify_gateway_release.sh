#!/usr/bin/env bash
# Fails unless cosign accepts every file in DIR against BUNDLE, and refuses a changed copy of each
# because its digest differs. The flags say who must have signed: a key, or a workflow's identity.
# Usage: verify_gateway_release.sh DIR BUNDLE COSIGN_FLAG...
set -euo pipefail
dir="$1"
bundle="$2"
shift 2
changed=$(mktemp)
trap 'rm -f "$changed"' EXIT
export COSIGN_MAX_ATTACHMENT_SIZE=1GB # cosign refuses a file over 128 MiB by default

verify() { cosign verify-blob-attestation --type slsaprovenance1 --bundle "$bundle" "$@"; }

for file in "$dir"/*; do
  verify "$@" "$file"
  cp "$file" "$changed"
  printf x >> "$changed"
  said=$(verify "$@" "$changed" 2>&1) || true
  if [[ "$said" != *"digests do not match"* ]]; then
    echo "::error::cosign did not refuse a changed $file for its digest. It said: $said"
    exit 1
  fi
  echo "refused, as it should be: a changed $file"
done
