"""Tool choice: request text -> tool (search / extract / research / browse).

Two stages, no LLM:

1. The tool table, keyed on five text features (features_more.TOOL_TABLE_FEATURES). Each key holds the label
   counts of the training requests that share it; a key seen fewer than `min_count` times backs off
   to a shorter prefix of the features, down to the overall label counts. It decides every tool.
2. When the table says search or research, a logistic model makes that one call: word and word-pair
   TF-IDF plus one-hot request features, scoring P(tool is research). It is the top threshold of an
   ordinal model over browse < extract < search < research, trained on the table's data plus further
   search/research questions. Extract and browse decisions are the table's, except one override
   (browse_override): an extract decision becomes browse when the request asks to find
   something by using a site from its root or a section.

Both are built offline into ``data/data_driven_v2/tool_table.json`` and ``tool_table_stage2.json``. Without the
stage-2 file, the choice is the table's alone.
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path
from typing import Any

from web_router.routing.data_driven_v2.browse_override import browse_override
from web_router.routing.data_driven_v2.features_more import featurize
from web_router.routing.data_driven_v2.stage2_features import featurize as featurize_stage2

DATA = Path(__file__).resolve().parents[2] / "data" / "data_driven_v2"
ARTIFACT = DATA / "tool_table.json"
STAGE2_ARTIFACT = DATA / "tool_table_stage2.json"
TOKEN_RE = re.compile(r"(?u)\b\w\w+\b")  # sklearn TfidfVectorizer's default token_pattern


@dataclass(frozen=True)
class Stage2:
    features: list[str]
    intercept: float
    # "feature=value" -> coefficient; a value not seen in training adds nothing
    onehot: dict[str, float]
    # term (word or "word word") -> [idf, coefficient]
    terms: dict[str, list[float]]
    threshold: float = 0.5

    def p_research(self, query: str) -> float:
        z = self.intercept
        for name, value in featurize_stage2(query, self.features).items():
            z += self.onehot.get(f"{name}={value}", 0.0)
        tokens = TOKEN_RE.findall(query.lower())
        grams = Counter(tokens + [f"{a} {b}" for a, b in pairwise(tokens)])
        vals = {g: (1.0 + math.log(c)) * self.terms[g][0] for g, c in grams.items() if g in self.terms}
        norm = math.sqrt(sum(v * v for v in vals.values()))
        if norm:
            z += sum(v / norm * self.terms[g][1] for g, v in vals.items())
        return 1.0 / (1.0 + math.exp(-z))


@dataclass(frozen=True)
class ToolChoice:
    features: list[str]
    labels: list[str]
    min_count: int
    # tables[n]: "v1|v2|...|vn" (the first n feature values) -> [count per label..., total]
    tables: list[dict[str, list[int]]]
    stage2: Stage2 | None = None
    # Provenance: the table's version, its build date, and one entry per training
    # source ({name, version, url, license, examples}, examples summing to the table total). Not used to route.
    version: str | None = None
    trained_at: str | None = None
    sources: list[dict[str, Any]] | None = None

    @classmethod
    def load(cls, path: Path = ARTIFACT, stage2_path: Path | None = STAGE2_ARTIFACT) -> ToolChoice:
        stage2 = Stage2(**json.loads(stage2_path.read_text())) if stage2_path and stage2_path.exists() else None
        return cls(**json.loads(path.read_text()), stage2=stage2)

    def predict_table(self, query: str) -> str:
        f = featurize(query, self.features)
        key = [f[n] for n in self.features]
        for n in range(len(self.features), -1, -1):
            hit = self.tables[n].get("|".join(key[:n]))
            if hit and (hit[-1] >= self.min_count or n == 0):
                counts = hit[:-1]
                return self.labels[counts.index(max(counts))]
        raise ValueError("tool table has no root row")

    def predict(self, query: str) -> str:
        tool = self.predict_table(query)
        if tool == "extract" and browse_override(query):
            return "browse"
        if self.stage2 is not None and tool in ("search", "research"):
            return "research" if self.stage2.p_research(query) > self.stage2.threshold else "search"
        return tool
