"""The import takes the delivered search-or-research model beside the tool table, and replays it in the golden file."""

from __future__ import annotations

import hashlib
import json
import sys
from collections.abc import Iterator
from importlib import resources
from pathlib import Path
from typing import Any

import pytest

from scripts import data_driven_router as importer
from scripts.data_driven_files import STAGE2_FILE
from tests import test_data_driven_lookup_release as delivery_fixtures
from web_router.exceptions import ConfigurationError
from web_router.routing.data_driven.stage2 import checked_stage2

release = delivery_fixtures.release
SHIPPED = resources.files("web_router").joinpath("data", "data_driven")
MODEL = {"features": ["words"], "intercept": 0.5, "onehot": {"words=<15": -2.0}, "terms": {"report": [1.0, 3.0]}}
TRAINING_CODE = {
    "__init__.py": "",
    "features.py": "def featurize(text, names):\n    return {name: 'x' for name in names}\n",
    "router1.py": (
        "import json\n"
        "from dataclasses import dataclass\n"
        "LOADED = []\n"
        "@dataclass\n"
        "class Stage2:\n"
        "    features: list\n"
        "    threshold: float\n"
        "    def p_research(self, query):\n"
        "        return 0.75 if 'report' in query else 0.25\n"
        "class Router1:\n"
        "    features = []\n"
        "    @classmethod\n"
        "    def load(cls, path, stage2_path):\n"
        "        LOADED.append(stage2_path)\n"
        "        router = cls()\n"
        "        router.stage2 = None\n"
        "        if stage2_path is not None:\n"
        "            data = json.loads(stage2_path.read_text())\n"
        "            router.stage2 = Stage2(data['features'], data['threshold'])\n"
        "        return router\n"
        "    def predict_table(self, query):\n"
        "        return 'search'\n"
        "    def predict(self, query):\n"
        "        if self.stage2 is None:\n"
        "            return 'search'\n"
        "        return 'research' if self.stage2.p_research(query) > self.stage2.threshold else 'search'\n"
    ),
    "stage2_features.py": "def featurize(text, names):\n    return {name: str(len(text)) for name in names}\n",
}


def _model(**changes: Any) -> dict[str, Any]:
    return {**MODEL, "threshold": 0.5, **changes}


def _deliver_model(source: Path, model: dict[str, Any]) -> bytes:
    content = (json.dumps(model) + "\n").encode()
    (source / importer.SOURCE_STAGE2).write_bytes(content)
    return content


def _manifest(output: Path) -> dict[str, Any]:
    return dict(json.loads((output / importer.DATA_DRIVEN_MANIFEST_FILE).read_bytes()))


def _release_bytes(output: Path) -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in output.iterdir()}


@pytest.fixture
def training_code(tmp_path: Path) -> Iterator[Path]:
    """A delivered training package whose router records the model path it was loaded with."""
    source = tmp_path / "training"
    package = source / "webrouter"
    (package / "artifacts").mkdir(parents=True)
    for name, code in TRAINING_CODE.items():
        (package / name).write_text(code, encoding="utf-8")
    (source / importer.SOURCE_TABLE).write_text("{}", encoding="utf-8")
    before = set(sys.modules)
    try:
        yield source
    finally:
        for name in set(sys.modules) - before:
            if name == "webrouter" or name.startswith("webrouter."):
                del sys.modules[name]
        while str(source) in sys.path:
            sys.path.remove(str(source))


def test_a_delivered_model_is_published_as_delivered_and_named_by_checksum(
    release: tuple[Path, Path, Path],
) -> None:
    source, output, _ = release
    content = _deliver_model(source, _model())
    assert importer.import_release(source, "0.1.1", []) == []
    assert (output / STAGE2_FILE).read_bytes() == content
    assert _manifest(output)["stage2"] == {
        "file": STAGE2_FILE,
        "sha256": hashlib.sha256(content).hexdigest(),
        "features": 1,
        "terms": 1,
    }


@pytest.mark.parametrize(
    "model",
    [
        _model(features=["no_such_feature"]),
        _model(threshold=None),
        _model(terms={"report": [1.0]}),
        _model(onehot={"words=<15": float("inf")}),
        {"features": ["words"]},
    ],
)
def test_a_model_the_router_would_refuse_stops_the_import(
    model: dict[str, Any], release: tuple[Path, Path, Path]
) -> None:
    source, output, _ = release
    _deliver_model(source, _model())
    importer.import_release(source, "0.1.1", [])
    before = _release_bytes(output)
    _deliver_model(source, model)
    with pytest.raises(ConfigurationError, match="search-or-research model is not usable"):
        importer.import_release(source, "0.1.2", [])
    assert _release_bytes(output) == before


def test_a_changed_model_needs_a_higher_release_version(release: tuple[Path, Path, Path]) -> None:
    source, output, _ = release
    _deliver_model(source, _model())
    importer.import_release(source, "0.1.1", [])
    importer.import_release(source, "0.1.1", [])
    before = _release_bytes(output)
    _deliver_model(source, _model(intercept=0.25))
    with pytest.raises(ValueError, match=r"model differs from the shipped one.*higher than '0\.1\.1'"):
        importer.import_release(source, "0.1.1", [])
    assert _release_bytes(output) == before
    assert importer.import_release(source, "0.1.2", []) == []
    assert checked_stage2(json.loads((output / STAGE2_FILE).read_bytes())).intercept == 0.25


def test_a_delivery_with_no_model_keeps_the_shipped_one(release: tuple[Path, Path, Path]) -> None:
    source, output, _ = release
    content = _deliver_model(source, _model())
    importer.import_release(source, "0.1.1", [])
    (source / importer.SOURCE_STAGE2).unlink()
    assert importer.import_release(source, "0.1.1", []) == []
    assert (output / STAGE2_FILE).read_bytes() == content


def test_golden_rows_replay_the_delivered_model_with_the_training_code(training_code: Path) -> None:
    _deliver_model(training_code, _model(features=["words", "length"]))
    rows = importer.golden_rows(training_code)
    loaded = sys.modules["webrouter.router1"].LOADED
    assert loaded == [training_code / importer.SOURCE_STAGE2]
    by_prompt = {row[0]: row for row in rows}
    report = next(prompt for prompt in by_prompt if "report" in prompt)
    assert by_prompt[report][2:] == ["search", [str(len(report))] * 2, 0.75, "research"]
    assert all(len(row) == 6 for row in rows)


def test_golden_rows_of_a_delivery_with_no_model_hold_the_table_alone(training_code: Path) -> None:
    rows = importer.golden_rows(training_code)
    assert sys.modules["webrouter.router1"].LOADED == [None]
    assert all(len(row) == 3 for row in rows)


def test_a_release_with_a_model_its_golden_rows_do_not_replay_is_refused(release: tuple[Path, Path, Path]) -> None:
    source, output, _ = release
    _deliver_model(source, json.loads(SHIPPED.joinpath(STAGE2_FILE).read_bytes()))
    wrong = importer.import_release(source, "0.1.1", [["weather", ["other", "none", "no", "no", "no"], "search"]])
    assert wrong == [importer.MSG_NO_MODEL_REPLAY]
    assert not output.exists() or STAGE2_FILE not in _release_bytes(output)
