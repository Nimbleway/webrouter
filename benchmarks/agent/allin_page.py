"""``allin.md``: the estimated all-in cost ``allin.py`` computed, as a page that says what each figure rests on."""

from __future__ import annotations

from typing import Any

from money import usd

NO_MODEL_COST = "model cost not reported"
INTRO = (
    "**Every figure here is an estimate**, made from this run's rows after it ended; `report.md` beside it states "
    "only what a provider reported. A Claude session's model cost is Anthropic's own figure. {rates} Each backend "
    "call is priced at the vendor's list price for its default mode; volume plans, negotiated rates and add-ons "
    "differ. A failed run still bills, so totals cover every run, and the cost per correct answer is the total "
    "over the runs graded correct. `≥` marks a lower bound: something that arm was billed for adds nothing, "
    "because its vendor publishes no price, the run did not record it, or nobody stated the model's cost; what "
    "was left out is listed below, and no ratio is read from a bound. Only calls a backend answered are "
    "recorded, so one that failed and was billed anyway is in no figure here.\n"
)
NO_RATES = "No `--openai-rates` were given, so an OpenAI arm shows no cost."
RATES = (
    "An OpenAI run is priced at the rates passed as `--openai-rates`: ${input:g}, ${cached_input:g} and ${output:g} "
    "per million input, cached input and output tokens, and ${web_search:g} per 1,000 built-in web searches."
)
HEAD = (
    "| Arm | Correct / runs | Model cost | Backend cost | All-in total | Per run (mean) | Per correct answer "
    "| Per correct vs baseline |\n|---|---|---|---|---|---|---|---|"
)


def markdown(result: dict[str, Any]) -> str:
    """The estimate as a page: what it rests on, each arm, the prices used and what was left out."""
    rates = result["openai_rates"]
    lines = ["# Estimated all-in cost\n", INTRO.format(rates=RATES.format(**rates) if rates else NO_RATES), HEAD]
    arms, baselines = result["arms"], result["baselines"]
    for name, a in arms.items():
        mark = "≥ " if a["lower_bound"] and a["allin_total_usd"] is not None else ""
        low = "≥ " if any(item != NO_MODEL_COST for item in a["unpriced"]) else ""
        model_mark = "≥ " if NO_MODEL_COST in a["unpriced"] and a["model_cost_usd"] is not None else ""
        backend = usd(a["backend_cost_usd"] or (None if low else 0.0))  # nothing priced of a bound is no figure
        ratio = _ratio(name, a, arms.get(baselines.get(a["platform"], ""), {}), baselines)
        lines.append(
            f"| `{name}` | {a['correct']} / {a['runs']} | {model_mark}{usd(a['model_cost_usd'])} "
            f"| {low if a['backend_cost_usd'] else ''}{backend} | {mark}{usd(a['allin_total_usd'])} "
            f"| {mark}{usd(a['allin_mean_usd'], 4)} | {mark}{usd(a['allin_per_correct_usd'], 4)} | {ratio} |"
        )
    lines += ["", "## Prices used\n", "| Call | List price per call | Source | Checked |\n|---|---|---|---|"]
    for call, p in result["prices"].items():
        source, checked = p["source_url"] or "n/a", p["checked"] or "n/a"
        lines.append(f"| `{call}` | {usd(p['usd_per_call'], 4)} | {source} | {checked} |")
    if any(a["unpriced"] for a in arms.values()):
        lines += ["", "## Left out\n"]
        for name, a in arms.items():
            items = ", ".join(f"{item} ({n})" for item, n in a["unpriced"].items())
            lines += [f"- `{name}`: {items} in {a['unpriced_runs']} runs"] if items else []
    return "\n".join(lines) + "\n"


def _ratio(name: str, arm: dict[str, Any], base: dict[str, Any], baselines: dict[str, str]) -> str:
    mine, theirs = arm["allin_per_correct_usd"], base.get("allin_per_correct_usd")
    if name in baselines.values() or mine is None or not theirs or arm["lower_bound"] or base.get("lower_bound"):
        return "—"
    return f"{mine / theirs:.2f}x"
