"""Compare candidate models on the DEV experiments only (never the reported ones).

Run: python -m evals.bakeoff          Finished runs are reused if the script is restarted.
"""
import hashlib
import json
import logging
import statistics
import time
from datetime import date
from pathlib import Path

from dotenv import load_dotenv

from evals.generate_experiments import TRUTH_PATH, content_hash
from src import config
from src.agent import prompts
from src.agent.graph import build_graph, run_config, start_state
from src.llm import OpenAILLM

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "evals" / "results" / "raw" / "bakeoff"
SUMMARY = ROOT / "evals" / "results" / "bakeoff_summary.json"
# USD per million tokens (input, output). From web search results, NOT verified with billing.
PRICES = {"gpt-5.4-nano": (0.20, 1.25), "gpt-5.4-mini": (0.75, 4.50), "gpt-5.5": (5.00, 30.00)}
SPEND_LIMIT = 5.00


def run_one(model: str, exp_id: str) -> dict:
    path = OUT / f"{model}_{exp_id}.json"
    if path.exists():
        return json.loads(path.read_text())
    state, started = start_state(exp_id), time.time()
    final = build_graph(OpenAILLM(model)).invoke(state, run_config(state["run_id"]))
    record = {"model": model, "seconds": round(time.time() - started, 1), **final}
    path.write_text(json.dumps(record, default=str))
    return record


def score(record: dict, answer: dict) -> dict:
    truth, verdict, budget = set(answer["labels"]), record["verdict"], record["budget"]
    got = set(verdict["labels"])
    bad_args = sum((e["result"]["error"] or {}).get("type") in ("invalid_argument", "unknown_tool")
                   for e in record["evidence"])
    blocked = sum(e["type"] == "guardrail_block" and e["guard"] in ("conclusion_rules", "repeat_check")
                  for e in record["events"])
    price_in, price_out = PRICES[record["model"]]
    estimate = verdict["corrected_estimate"]
    truth_effect = answer["true_effect"]
    error = None
    if truth != {"genuine"} and truth_effect is not None and estimate \
            and estimate["relative_lift"] is not None:
        error = abs(estimate["relative_lift"] - truth_effect)
    return {
        "two_cause": len(truth) == 2, "genuine": truth == {"genuine"},
        "exact": got == truth, "partial": len(truth) == 2 and len(got & truth) == 1,
        "false_alarm": truth == {"genuine"} and bool(got - {"genuine"}),
        "missed": truth != {"genuine"} and verdict["trust"] == "trustworthy",
        "estimate_error": error,
        "estimate_expected": truth != {"genuine"} and truth_effect is not None,
        "calls": budget["llm_calls"], "bad_calls": bad_args + blocked + budget["malformed"],
        "tokens_in": budget["tokens_in"], "tokens_out": budget["tokens_out"],
        "cost": (budget["tokens_in"] * price_in + budget["tokens_out"] * price_out) / 1e6,
        "seconds": record["seconds"], "status": record["status"],
    }


def summarise(rows: list[dict]) -> dict:
    single = [r for r in rows if not r["two_cause"]]
    two = [r for r in rows if r["two_cause"]]
    errors = [r["estimate_error"] for r in rows if r["estimate_error"] is not None]
    statuses = [r["status"] for r in rows]
    return {
        "runs": len(rows),
        "single_exact": f"{sum(r['exact'] for r in single)}/{len(single)}",
        "two_cause_exact": f"{sum(r['exact'] for r in two)}/{len(two)}",
        "two_cause_one_of_two": sum(r["partial"] for r in two),
        "false_alarms_on_genuine": f"{sum(r['false_alarm'] for r in rows)}/{sum(r['genuine'] for r in rows)}",
        "defect_called_trustworthy": sum(r["missed"] for r in rows),
        "estimates_given": f"{len(errors)}/{sum(r['estimate_expected'] for r in rows)}",
        "estimate_mean_abs_error": round(statistics.mean(errors), 3) if errors else None,
        "bad_call_rate": round(sum(r["bad_calls"] for r in rows) / max(sum(r["calls"] for r in rows), 1), 3),
        "mean_calls": round(statistics.mean(r["calls"] for r in rows), 1),
        "mean_tokens_in": round(statistics.mean(r["tokens_in"] for r in rows)),
        "mean_tokens_out": round(statistics.mean(r["tokens_out"] for r in rows)),
        "cost_per_run": round(statistics.mean(r["cost"] for r in rows), 5),
        "cost_total": round(sum(r["cost"] for r in rows), 3),
        "median_seconds": statistics.median(r["seconds"] for r in rows),
        "max_seconds": max(r["seconds"] for r in rows),
        "not_concluded": {s: statuses.count(s) for s in set(statuses) - {"concluded"}},
    }


def main() -> None:
    load_dotenv(ROOT / ".env")
    logging.basicConfig(level=logging.ERROR)
    OUT.mkdir(parents=True, exist_ok=True)
    truth = json.loads(TRUTH_PATH.read_text())
    dev = sorted(e for e, a in truth.items() if a["set"] == "dev")
    scores: dict[str, list[dict]] = {model: [] for model in PRICES}
    spent = 0.0
    for exp_id in dev:  # every model on one experiment before moving on
        if spent >= SPEND_LIMIT:
            print("spend limit reached, stopping")
            break
        for model in PRICES:
            row = score(run_one(model, exp_id), truth[exp_id])
            scores[model].append(row)
            spent += row["cost"]
            print(f"{exp_id} {model:13} exact={row['exact']!s:5} status={row['status']:16} "
                  f"calls={row['calls']:2} {row['seconds']:5}s  spent=${spent:.3f}", flush=True)
    report = {
        "date": date.today().isoformat(), "experiments": len(dev), "runs_per_experiment": 1,
        "database_sha256": content_hash(config.DB_PATH),
        "prompt_sha256": hashlib.sha256((prompts.SYSTEM + json.dumps(prompts.check_functions())
                                         + json.dumps(prompts.CONCLUDE)).encode()).hexdigest(),
        "prices_usd_per_million_unverified": PRICES, "total_cost": round(spent, 3),
        "models": {model: summarise(rows) for model, rows in scores.items() if rows},
    }
    SUMMARY.write_text(json.dumps(report, indent=1) + "\n")
    print(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
