"""Import a data-driven router release: ``make data-driven-router SOURCE=<folder> VERSION=0.2.0 [LOOKUP=<file>]
[METHODS=<file>]``.

``SOURCE`` is the folder a training run delivers: a ``webrouter`` package with ``features.py``, ``router1.py``
and ``artifacts/router1.json``, and for a release with a search-or-research model, ``stage2_features.py`` and
``artifacts/router1_stage2.json``. This script

1. runs that code on the fixed requests of :mod:`scripts.data_driven_prompts`, with the delivered model loaded,
   and writes what it returned to ``tests/data/data_driven/golden.jsonl.gz`` (:mod:`scripts.data_driven_replay`);
2. copies the table to ``src/web_router/data/data_driven/tool_table.json`` and the model to ``stage2.json``, and
   writes ``manifest.json`` beside them, with the version, each file's checksum and the delivered training-source
   metadata. A delivery with no model keeps the shipped one, checked against its checksum;
3. with ``LOOKUP``, the delivered lookup table, writes ``provider_table.json``: each search row web-router can
   run as measured, by candidate id (:mod:`scripts.data_driven_providers`), named in the manifest by checksum.
   Without it the shipped provider table stays. ``VERSION`` is the delivered table's own; to refresh the provider
   table alone, pass the shipped ``SOURCE`` again with ``LOOKUP`` and a higher version;
4. with ``METHODS``, the delivered method table, copies it to ``method_table.json``, every row checked as the
   router checks it, a browse row's ``cost_p90`` among them (:mod:`scripts.data_driven_files`). Without it the
   shipped method table stays. A changed model or method table takes a version higher than the shipped release's;
5. replays the golden file against web-router's own features, table, model and browse rule, and exits non-zero
   with the first differences when they disagree: then ``routing/data_driven/patterns.py`` or
   ``stage2_patterns.py`` no longer matches the training code and has to be updated from it.

Nothing is replaced until every staged file has been read back against its manifest checksum and the golden file
replayed. The training code is imported and run, so only point this at a delivery you trust.
"""

from __future__ import annotations

import argparse
import gzip
import importlib
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from scripts.data_driven_files import SOURCE_STAGE2, changed, check_changed_version, delivered, staged_json
from scripts.data_driven_manifest import (
    CARRIED_ENTRIES,
    PROVIDER_ENTRY,
    PROVIDER_FILE,
    TABLE_FILE,
    carried,
    carried_entries,
    check_provider_version,
    check_version,
    left_out,
    provider_entry,
    shipped,
    tool_entry,
)
from scripts.data_driven_prompts import prompts
from scripts.data_driven_replay import (
    MODEL_ROW,
    MSG_NO_MODEL_REPLAY,
    MSG_NO_MODEL_SHIPPED,
    P_RESEARCH_BOUND,
    differences,
)
from web_router.constants_data_driven import (
    DATA_DRIVEN_DATA_DIR,
    DATA_DRIVEN_MANIFEST_FILE,
    DATA_DRIVEN_ROUTER_NAME,
    DATA_DRIVEN_SCHEMA,
)
from web_router.routing.data_driven.methods import METHOD_ENTRY, checked_rows
from web_router.routing.data_driven.stage2 import STAGE2_ENTRY, checked_stage2
from web_router.routing.data_driven.table import checked_table

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT.joinpath("src", "web_router", *DATA_DRIVEN_DATA_DIR)
GOLDEN = ROOT / "tests" / "data" / "data_driven" / "golden.jsonl.gz"
SOURCE_TABLE = Path("webrouter") / "artifacts" / "router1.json"
SHOWN = 10
__all__ = [
    "MSG_NO_MODEL_REPLAY",
    "MSG_NO_MODEL_SHIPPED",
    "P_RESEARCH_BOUND",
    "SOURCE_STAGE2",
    "differences",
    "golden_rows",
    "import_release",
    "main",
    "write_release",
]


def golden_rows(source: Path) -> list[list[Any]]:
    """Each fixed request with what the training code gives it, with the delivered model loaded when there is one.

    A row holds the tool table's feature values and method; with a model, also the model's feature values, its
    research score and the method the training code routes the request to (:mod:`scripts.data_driven_replay`).
    """
    sys.path.insert(0, str(source))
    features = importlib.import_module("webrouter.features")
    model = source / SOURCE_STAGE2
    router = importlib.import_module("webrouter.router1").Router1.load(
        source / SOURCE_TABLE, stage2_path=model if model.is_file() else None
    )
    stage2 = router.stage2
    stage2_features = None if stage2 is None else importlib.import_module("webrouter.stage2_features")
    rows = []
    for prompt in prompts():
        values = features.featurize(prompt, router.features)
        row = [prompt, [values[name] for name in router.features], router.predict_table(prompt)]
        if stage2_features is not None:
            found = stage2_features.featurize(prompt, stage2.features)
            row += [[found[name] for name in stage2.features], stage2.p_research(prompt), router.predict(prompt)]
        rows.append(row)
    return rows


def write_release(
    source: Path,
    version: str,
    *,
    destination: Path | None = None,
    lookup: Path | None = None,
    methods: Path | None = None,
) -> list[str]:
    """Copy the tool table and the delivered model and method table, build the provider table from ``lookup`` when
    given, and write the manifest naming them. Return the files written besides the tool table and manifest.

    What the import does not bring is kept from the shipped release, checked against its checksum.
    """
    table = (source / SOURCE_TABLE).read_bytes()
    entry, before = tool_entry(table), shipped(DATA)
    brought = delivered(source, methods)
    differ = changed(before, brought)
    check_changed_version(before, differ, version)
    check_version(entry, version, before, lookup is not None or bool(differ))
    destination = DATA if destination is None else destination
    destination.mkdir(parents=True, exist_ok=True)
    (destination / TABLE_FILE).write_bytes(table)
    manifest = {
        "_about": "The data-driven router's release: one version for its data files and the features they were "
        "trained with. Written by `make data-driven-router`; do not edit by hand.",
        "router": DATA_DRIVEN_ROUTER_NAME,
        "version": version,
        "schema": DATA_DRIVEN_SCHEMA,
        "built": datetime.now(UTC).date().isoformat(),
        "tool_table": entry,
    }
    providers = provider_entry(lookup, destination) if lookup is not None else carried(before, DATA)
    if providers is not None:
        check_provider_version(before, providers, version)
        manifest[PROVIDER_ENTRY] = providers
    kept = carried_entries(before, DATA, brought)
    for name, (named, content) in brought.items():
        (destination / named["file"]).write_bytes(content)
        kept[name] = named
    manifest.update((name, kept[name]) for name in CARRIED_ENTRIES if name in kept)
    (destination / DATA_DRIVEN_MANIFEST_FILE).write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return [named["file"] for named, _ in brought.values()]


def staged_check(staged: Path, version: str, rows: list[list[Any]]) -> list[str]:
    """Read every staged file back as the router will, each against its manifest checksum, and replay ``rows``."""
    manifest = json.loads((staged / DATA_DRIVEN_MANIFEST_FILE).read_bytes())
    table = checked_table(version, staged_json("tool_table", manifest["tool_table"], staged))
    if METHOD_ENTRY in manifest:
        checked_rows(staged_json(METHOD_ENTRY, manifest[METHOD_ENTRY], staged, DATA)["rows"])
    stage2 = None
    if STAGE2_ENTRY in manifest:
        stage2 = checked_stage2(staged_json(STAGE2_ENTRY, manifest[STAGE2_ENTRY], staged, DATA))
        if any(len(row) != MODEL_ROW for row in rows):
            return [MSG_NO_MODEL_REPLAY]
    return differences(rows, table=table, stage2=stage2)


def _backup(outputs: list[tuple[Path, Path]], staged: Path) -> dict[Path, Path]:
    backups = {}
    for index, (_, destination) in enumerate(outputs):
        if destination.exists():
            backup = staged / f"previous-{index}"
            backup.write_bytes(destination.read_bytes())
            backups[destination] = backup
    return backups


def _publish(outputs: list[tuple[Path, Path]], backups: dict[Path, Path]) -> None:
    published = []
    try:
        for artifact, destination in outputs:
            artifact.replace(destination)
            published.append(destination)
    except OSError:
        for destination in reversed(published):
            if backup := backups.get(destination):
                backup.replace(destination)
            else:
                destination.unlink()
        raise


def import_release(
    source: Path, version: str, rows: list[list[Any]], lookup: Path | None = None, methods: Path | None = None
) -> list[str]:
    """Stage, check and replay every output before replacing any file in the existing release."""
    with TemporaryDirectory(dir=DATA.parent) as temporary:
        staged = Path(temporary)
        brought = write_release(source, version, destination=staged, lookup=lookup, methods=methods)
        lines = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)
        golden = staged / GOLDEN.name
        golden.write_bytes(gzip.compress(lines.encode("utf-8"), mtime=0))
        wrong = staged_check(staged, version, rows)
        if wrong:
            return wrong
        DATA.mkdir(parents=True, exist_ok=True)
        GOLDEN.parent.mkdir(parents=True, exist_ok=True)
        names = (TABLE_FILE, DATA_DRIVEN_MANIFEST_FILE, *((PROVIDER_FILE,) if lookup is not None else ()), *brought)
        outputs = [(staged / name, DATA / name) for name in names]
        outputs.append((golden, GOLDEN))
        _publish(outputs, _backup(outputs, staged))
    return []


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--source", type=Path, required=True, help="the delivered folder holding webrouter/")
    parser.add_argument("--version", required=True, help="the release's version, such as 0.2.0")
    parser.add_argument("--lookup", type=Path, help="the delivered lookup table, to rebuild the provider table")
    parser.add_argument("--methods", type=Path, help="the delivered method table, to replace the shipped one")
    args = parser.parse_args()
    rows = golden_rows(args.source.resolve())
    wrong = import_release(args.source.resolve(), args.version, rows, args.lookup, args.methods)
    for line in wrong[:SHOWN]:
        print(line, file=sys.stderr)
    for row in left_out(DATA) if args.lookup is not None and not wrong else ():
        print(f"left out {row['arm']}: {row['why']}", file=sys.stderr)
    print(f"data-driven router {args.version}: {len(rows)} golden requests, {len(wrong)} differences")
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
