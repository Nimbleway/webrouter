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
  for its default mode in ``web_router.prices``. A call whose vendor publishes no price adds nothing, and the
  arm's figures are then marked a lower bound, with the calls left out. So are those of a run from before rows
  recorded their calls.

A failed run still bills, so the totals cover every run, and the cost per correct answer is the total over the
runs graded correct. It writes ``allin.json`` and ``allin.md`` into the run's folder, or ``--out``.
"""

from __future__ import annotations

import argparse
import json
import statistics
from collections import Counter
from pathlib import Path
from typing import Any

import report  # benchmarks/agent/report.py, beside this module

from web_router import prices

RATE_KEYS = ("input", "cached_input", "output", "web_search")
PER_TOKENS, PER_SEARCHES = 1_000_000, 1_000
METHOD_OF = {"search": "search", "read": "extract"}
REPORTED, ESTIMATED = "reported by Anthropic", "estimated at --openai-rates"
MSG_RATES = "--openai-rates takes {keys} as name=value pairs, comma-separated; got {value!r}"
JSON_FILE, MARKDOWN_FILE = "allin.json", "allin.md"
UNRECORDED = "calls not recorded"


def parse_rates(value: str) -> dict[str, float]:
    """``input=1.25,cached_input=0.125,output=10,web_search=10`` as a dict; every key is required."""
    try:
        rates = {k.strip(): float(v) for k, v in (pair.split("=") for pair in value.split(","))}
    except ValueError:
        rates = {}
    if set(rates) != set(RATE_KEYS) or any(v < 0 for v in rates.values()):
        raise argparse.ArgumentTypeError(MSG_RATES.format(keys=", ".join(RATE_KEYS), value=value))
    return rates


def model_cost(row: dict[str, Any], platform: str, rates: dict[str, float] | None) -> float | None:
    """What the model's provider billed for one run: reported on Claude, priced at ``rates`` on OpenAI."""
    if platform == report.CLAUDE:
        return row.get("list_cost_usd")
    if rates is None:
        return None
    cached = row.get("cached_input_tokens") or 0
    tokens = (row.get("input_tokens", 0) - cached) * rates["input"] + cached * rates["cached_input"]
    tokens += row.get("output_tokens", 0) * rates["output"]
    return tokens / PER_TOKENS + (row.get("web_searches") or 0) * rates["web_search"] / PER_SEARCHES


def backend_cost(row: dict[str, Any]) -> tuple[float, list[str]]:
    """One run's backend calls at list price, and the calls no price is published for."""
    if row.get("calls") is None and (row.get("providers") or row.get("searches") or row.get("extract_urls")):
        return 0.0, [UNRECORDED]  # an older run: it called a backend, but its rows do not say which call was which
    total, unpriced = 0.0, []
    for call in row.get("calls") or []:
        vendor, _, kind = call.partition(":")
        price = prices.estimate(vendor, METHOD_OF[kind]) if kind in METHOD_OF else None
        if price is None:
            unpriced.append(call)
        else:
            total += price
    return total, unpriced


def arm_cost(rows: list[dict[str, Any]], platform: str, rates: dict[str, float] | None) -> dict[str, Any]:
    """One arm's totals. ``allin_*`` are ``None`` when its model's cost is unknown for any run."""
    models = [model_cost(r, platform, rates) for r in rows]
    backends = [backend_cost(r) for r in rows]
    unpriced = Counter(call for _, calls in backends for call in calls)
    correct = sum(1 for r in rows if not r.get("error") and r.get("grade") == "correct")
    known = all(m is not None for m in models)
    runs = [m + b for m, (b, _) in zip(models, backends, strict=True) if m is not None] if known else []
    total = sum(runs) if runs else None
    return {
        "runs": len(rows),
        "correct": correct,
        "model_cost_usd": sum(m for m in models if m is not None) if known and rows else None,
        "model_cost_source": (REPORTED if platform == report.CLAUDE else ESTIMATED) if known and rows else None,
        "backend_cost_usd": sum(b for b, _ in backends),
        "allin_total_usd": total,
        "allin_mean_usd": statistics.mean(runs) if runs else None,
        "allin_median_usd": statistics.median(runs) if runs else None,
        "allin_per_correct_usd": total / correct if total is not None and correct else None,
        "lower_bound": bool(unpriced),
        "unpriced_calls": dict(unpriced.most_common()),
        "unpriced_runs": sum(1 for _, calls in backends if calls),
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
    vendor, _, kind = call.partition(":")
    row = prices.price(vendor, METHOD_OF[kind]) if kind in METHOD_OF else None
    if row is None:
        return {"usd_per_call": None, "source_url": None, "checked": None}
    return {
        "usd_per_call": prices.estimate(vendor, METHOD_OF[kind]),
        "source_url": row.source_url,
        "checked": row.checked.isoformat() if row.checked else None,
    }


def markdown(result: dict[str, Any]) -> str:
    """The estimate as a page: what it rests on, each arm, and the prices used."""
    lines = [
        "# Estimated all-in cost\n",
        "**Every figure here is an estimate**, made from this run's rows after it ended; `report.md` beside it "
        "states only what a provider reported. A Claude session's model cost is Anthropic's own figure. "
        + _rates_line(result["openai_rates"])
        + " Each backend call is priced at the vendor's list price for its default mode; volume plans, "
        "negotiated rates and add-ons differ. A failed run still bills, so totals cover every run, and the cost "
        "per correct answer is the total over the runs graded correct. `≥` marks a lower bound: some of that "
        "arm's calls have no published price and add nothing.\n",
        "| Arm | Correct / runs | Model cost | Backend cost | All-in total | Per run (mean) | Per correct answer "
        "| Per correct vs baseline |\n|---|---|---|---|---|---|---|---|",
    ]
    arms, baselines = result["arms"], result["baselines"]
    for name, a in arms.items():
        low = "≥ " if a["lower_bound"] else ""
        mark = low if a["allin_total_usd"] is not None else ""
        ratio = _ratio(name, a, arms.get(baselines.get(a["platform"], ""), {}), baselines)
        lines.append(
            f"| `{name}` | {a['correct']} / {a['runs']} | {_usd(a['model_cost_usd'])} "
            f"| {low}{_usd(a['backend_cost_usd'])} | {mark}{_usd(a['allin_total_usd'])} "
            f"| {mark}{_usd(a['allin_mean_usd'], 4)} | {mark}{_usd(a['allin_per_correct_usd'], 4)} | {ratio} |"
        )
    lines += ["", "## Prices used\n", "| Call | List price per call | Source | Checked |\n|---|---|---|---|"]
    for call, p in result["prices"].items():
        source, checked = p["source_url"] or "n/a", p["checked"] or "n/a"
        lines.append(f"| `{call}` | {_usd(p['usd_per_call'], 4)} | {source} | {checked} |")
    unpriced = {n: a["unpriced_calls"] for n, a in arms.items() if a["unpriced_calls"]}
    if unpriced:
        lines += ["", "## Calls left out\n"]
        lines += [
            f"- `{n}`: {', '.join(f'{c} ({k})' for c, k in calls.items())} in {arms[n]['unpriced_runs']} runs"
            for n, calls in unpriced.items()
        ]
    return "\n".join(lines) + "\n"


def _rates_line(rates: dict[str, float] | None) -> str:
    if rates is None:
        return "No `--openai-rates` were given, so an OpenAI arm shows no cost."
    return (
        f"An OpenAI run is priced at the rates passed as `--openai-rates`: ${rates['input']:g}, "
        f"${rates['cached_input']:g} and ${rates['output']:g} per million input, cached input and output tokens, "
        f"and ${rates['web_search']:g} per 1,000 built-in web searches."
    )


def _ratio(name: str, arm: dict[str, Any], base: dict[str, Any], baselines: dict[str, str]) -> str:
    mine, theirs = arm["allin_per_correct_usd"], base.get("allin_per_correct_usd")
    if name in baselines.values() or mine is None or not theirs:
        return "—"
    # A lower bound on either side leaves the ratio a bound no one can read a direction from.
    return "—" if arm["lower_bound"] or base.get("lower_bound") else f"{mine / theirs:.2f}x"


def _usd(value: float | None, digits: int = 2) -> str:
    return "n/a" if value is None else f"${value:,.{digits}f}"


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
