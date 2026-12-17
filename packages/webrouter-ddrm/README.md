# webrouter-ddrm

The tables and model behind [webrouter](https://pypi.org/project/webrouter/)'s `data-driven` router.
`webrouter` installs this package and reads it; there is nothing to import or configure here.

It has its own version so newly measured tables can ship without a `webrouter` release. To choose one:

```bash
pip install "webrouter-ddrm==0.2.0"
```

Every routing decision's `reason` starts with the version in use.

## What is in it

`manifest.json` names the release's version, the schema it is written in, and each file with its SHA-256.
`webrouter` checks the schema and every checksum before it routes.

| File | Manifest entry | Holds |
| --- | --- | --- |
| `tool_table.json` | `tool_table` | Counts of labelled requests per method, by feature values |
| `provider_table.json` | `provider_table` | Measured quality, cost and latency of search's backends |
| `method_table.json` | `method_table` | Measured backends and tiers for every method |
| `stage2.json` | `stage2` | The model that picks between search and research |

## Versions

`webrouter` accepts any release below the next major version, so a fresh install takes the newest one.
Release a new major version when any published `webrouter` that accepts this range could not read it: a new `schema`, or a
feature or method its code does not know. `webrouter` then has to raise its range to use it.

## Release it

1. Import the training run's delivery from the repository root. This writes the files and the version:
   `make data-driven-router SOURCE=<folder> VERSION=x.y.z`.
2. Add the version to the [changelog](https://github.com/Nimbleway/webrouter/blob/main/packages/webrouter-ddrm/CHANGELOG.md).
   Update the release facts in `docs/smart-routing.mdx`. Open a pull request and merge it.
3. Tag that commit on `main` and run the release workflow on the tag:

   ```bash
   git tag ddrm-vX.Y.Z && git push origin ddrm-vX.Y.Z
   gh workflow run release-ddrm.yml --ref ddrm-vX.Y.Z -f tag=ddrm-vX.Y.Z
   ```

4. Approve the `pypi-ddrm` deployment. The workflow publishes to PyPI.
