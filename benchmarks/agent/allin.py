"""An agent benchmark run's estimated all-in cost: the model's bill and every backend's, per correct answer.

``report.md`` states only what a provider reported, so it leaves a web-router backend's charges out and shows an
OpenAI run no cost. This prices the same rows, in files of their own, every figure an estimate:

    uv run python benchmarks/agent/allin.py benchmarks/agent/results/<run> \\
        --openai-rates input=1.25,cached_input=0.125,output=10,web_search=10

- **The model:** a Claude session's cost is what Anthropic reported for it, its own web searches included. An
  OpenAI run is priced only at ``--openai-rates``, the rates you read from OpenAI's pricing page for the run's
  model: US dollars per million input, cached input and output tokens, and per 1,000 built-in web searches.
  Without them an OpenAI arm shows no cost; no rate is built in.
- **The backends:** each call a row recorded (``<vendor>:search``, ``<vendor>:read``) at the vendor's list price
  for its default mode in ``web_router.prices``.
- **Lower bounds:** a call whose vendor publishes no price adds nothing, and neither do the calls of a run from
  before rows recorded them or a run whose model cost nobody stated. That arm's figures are marked a lower bound
  and what was left out is named.

A failed run still bills, so the totals cover every run, and the cost per correct answer is the total over the
runs graded correct. It writes ``allin.json`` and ``allin.md`` into the run's folder, or ``--out``.
"""

from __future__ import annotations

import argparse
import json
import math
import statistics
from collections import Counter
from pathlib import Path
from typing import Any

import report  # benchmarks/agent/report.py, beside this module
from allin_page import NO_MODEL_COST, markdown  # and allin_page.py

from web_router import prices

RATE_KEYS = ("input", "cached_input", "output", "web_search")
PER_TOKENS, PER_SEARCHES = 1_000_000, 1_000
METHOD_OF = {"search": "search", "read": "extract"}
REPORTED, ESTIMATED = "reported by Anthropic", "estimated at --openai-rates"
MSG_RATES = "--openai-rates takes {keys} as name=value pairs, comma-separated; got {value!r}"
JSON_FILE, MARKDOWN_FILE = "allin.json", "allin.md"
UNRECORDED = "calls not recorded"


def parse_rates(value: str) -> dict[str, float]:
    """``input=1.25,cached_input=0.125,output=10,web_search=10`` as a dict: every key once, each a finite amount."""
    try:
        pairs = [(k.strip(), float(v)) for k, v in (pair.split("=") for pair in value.split(","))]
    except ValueError:
        pairs = []
    rates = dict(pairs)
    whole = len(pairs) == len(RATE_KEYS) and set(rates) == set(RATE_KEYS)
    if not whole or not all(math.isfinite(v) and v >= 0 for v in rates.values()):
        raise argparse.ArgumentTypeError(MSG_RATES.format(keys=", ".join(RATE_KEYS), value=value))
    return rates


def model_cost(row: dict[str, Any], platform: str, rates: dict[str, float] | None) -> float | None:
    """What the model's provider billed for one run: reported on Claude, priced at ``rates`` on OpenAI.

    ``None`` is a cost nobody stated: no figure from Anthropic, no rates, an answered run with no token count, or
    a row from before cached input was counted apart, which would be priced whole at the full rate. A run that
    failed before OpenAI counted a token is priced at what it reported: nothing.
    """
    if platform == report.CLAUDE:
        return row.get("list_cost_usd")
    if rates is None or row.get("cached_input_tokens") is None:
        return None
    if not row.get("input_tokens") and not row.get("error"):
        return None
    cached = row["cached_input_tokens"]
    tokens = ((row.get("input_tokens") or 0) - cached) * rates["input"] + cached * rates["cached_input"]
    tokens += (row.get("output_tokens") or 0) * rates["output"]
    return tokens / PER_TOKENS + (row.get("web_searches") or 0) * rates["web_search"] / PER_SEARCHES


def priced_as(call: str) -> tuple[str, str | None]:
    """A recorded call (``nimble:read``) as the vendor and the price list's method, ``None`` for a kind it lacks."""
    vendor, _, kind = call.partition(":")
    return vendor, METHOD_OF.get(kind)


def backend_cost(row: dict[str, Any]) -> tuple[float, list[str]]:
    """One run's backend calls at list price, and the calls no price is published for."""
    if row.get("calls") is None and (row.get("providers") or row.get("searches") or row.get("extract_urls")):
        return 0.0, [UNRECORDED]  # an older run: it called a backend, but its rows do not say which call was which
    total, unpriced = 0.0, []
    for call in row.get("calls") or []:
        vendor, method = priced_as(call)
        price = prices.estimate(vendor, method) if method else None
        if price is None:
            unpriced.append(call)
        else:
            total += price
    return total, unpriced


def arm_cost(rows: list[dict[str, Any]], platform: str, rates: dict[str, float] | None) -> dict[str, Any]:
    """One arm's totals: ``allin_*`` are ``None`` when no run's model cost is known, a lower bound when some are not."""
    models = [model_cost(r, platform, rates) for r in rows]
    backends = [backend_cost(r) for r in rows]
    left_out = [calls + ([NO_MODEL_COST] if m is None else []) for m, (_, calls) in zip(models, backends, strict=True)]
    unpriced = Counter(item for items in left_out for item in items)
    correct = sum(1 for r in rows if not r.get("error") and r.get("grade") == "correct")
    known = any(m is not None for m in models)
    runs = [(m or 0.0) + b for m, (b, _) in zip(models, backends, strict=True)] if known else []
    total = sum(runs) if runs else None
    return {
        "runs": len(rows),
        "correct": correct,
        "model_cost_usd": sum(m or 0.0 for m in models) if known else None,
        "model_cost_source": (REPORTED if platform == report.CLAUDE else ESTIMATED) if known else None,
        "backend_cost_usd": sum(b for b, _ in backends),
        "allin_total_usd": total,
        "allin_mean_usd": statistics.mean(runs) if runs else None,
        "allin_median_usd": statistics.median(runs) if runs else None,
        "allin_per_correct_usd": total / correct if total is not None and correct else None,
        "lower_bound": bool(unpriced),
        "unpriced": dict(unpriced.most_common()),
        "unpriced_runs": sum(1 for items in left_out if items),
        "calls": dict(Counter(c for r in rows for c in r.get("calls") or []).most_common()),
    }


def build(rows: list[dict[str, Any]], setup: dict[str, Any], rates: dict[str, float] | None) -> dict[str, Any]:
    """Every arm priced, with the list prices used and where each was read."""
    summary, _ = report.build(rows, setup)
    arms = {
        arm: {
            **arm_cost([r for r in rows if r["arm"] == arm], figures["platform"], rates),
            "platform": figures["platform"],
        }
        for arm, figures in summary["arms"].items()
    }
    used = sorted({call for a in arms.values() for call in a["calls"]})
    return {
        "estimate": True,
        "openai_rates": rates,
        "baselines": summary["baselines"],
        "arms": arms,
        "prices": {call: _price_of(call) for call in used},
    }


def _price_of(call: str) -> dict[str, Any]:
    vendor, method = priced_as(call)
    row = prices.price(vendor, method) if method else None
    if row is None:
        return {"usd_per_call": None, "source_url": None, "checked": None}
    return {
        "usd_per_call": prices.estimate(vendor, method),
        "source_url": row.source_url,
        "checked": row.checked.isoformat() if row.checked else None,
    }


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("folder", type=Path, help="a finished run's folder")
    parser.add_argument("--openai-rates", type=parse_rates, default=None, help=", ".join(RATE_KEYS) + " as name=value")
    parser.add_argument("--out", type=Path, default=None, help="where to write; the run's folder by default")
    args = parser.parse_args(argv)
    result = build(*report.read(args.folder), args.openai_rates)
    out = args.out or args.folder
    out.mkdir(parents=True, exist_ok=True)
    (out / JSON_FILE).write_text(json.dumps(result, indent=2), encoding="utf-8")
    (out / MARKDOWN_FILE).write_text(markdown(result), encoding="utf-8")
    print(f"wrote {out / JSON_FILE} and {out / MARKDOWN_FILE}")


if __name__ == "__main__":
    main()
