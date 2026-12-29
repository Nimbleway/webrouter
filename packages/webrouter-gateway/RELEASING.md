# Releasing the Gateway

The Gateway is released apart from the library. A library release is a `vX.Y.Z` tag run through `release.yml`;
a Gateway release is a `gateway-vX.Y.Z` tag run through
[`gateway-release.yml`](../../.github/workflows/gateway-release.yml). Neither publishes the other.
No Gateway release has been signed yet, and the workflow publishes nothing: its files are downloads on the
run's page. A signed run does leave a permanent public record: its provenance goes to Sigstore's
transparency log.

A run builds four files:

- the wheel and the sdist
- `webrouter-gateway-image-linux-amd64.tar.gz`: the image, for `docker load`
- `webrouter-gateway-image.spdx.json`: the SBOM, a list of the packages found in the image

The browser worker's image is not part of a release.

## Verify a download

Install [cosign](https://docs.sigstore.dev/cosign/system_config/installation/) 3. Then, in the folder that holds
`provenance.sigstore.json`, check each file against the release you expect:

```bash
export COSIGN_MAX_ATTACHMENT_SIZE=1GB # cosign refuses a file over 128 MiB by default
cosign verify-blob-attestation --type slsaprovenance1 --bundle provenance.sigstore.json \
  --certificate-identity https://github.com/Nimbleway/webrouter/.github/workflows/gateway-release.yml@refs/tags/gateway-v0.1.0 \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com \
  dist/webrouter_gateway-0.1.0-py3-none-any.whl
```

It prints `Verified OK` when that workflow, on that tag, signed exactly this file. Anything else is an
error: don't install the file.

## Dry run

```bash
gh workflow run gateway-release.yml --ref main
```

This builds everything, installs the wheel in a clean environment, signs the files with a key made for the run
and thrown away, and checks that a changed file is refused. Nothing is signed as WebRouter. It takes the
library from PyPI, so it fails while the Gateway needs library code that is not released.

A pull request that changes the Gateway's Dockerfile, its dependencies or the release workflow runs the same
checks with the library from its own commit.

## Release

1. Release the library first if the Gateway needs it. The wheel accepts one library minor, set by the
   `webrouter[mcp]` pin in `pyproject.toml`.
2. Set `version` in `pyproject.toml`, run `uv lock`, and merge that to `main`.
3. Do a dry run on `main`.
4. Tag that commit `gateway-vX.Y.Z`, then run
   `gh workflow run gateway-release.yml --ref gateway-vX.Y.Z`.
5. Approve the `gateway-release` deployment. The `gateway-signed` download then holds the files and
   `provenance.sigstore.json`. Save a copy: the download expires, after 90 days by default.

## Set up signing, once

The sign job is skipped until these are done, in this order:

1. Add tag rules for `gateway-v*`: who may create one, and no moving or deleting.
2. Create the `gateway-release` environment with required reviewers, and allow only `gateway-v*` tags to
   deploy to it.
3. Set the repository variable `GATEWAY_SIGNING` to `true`.
