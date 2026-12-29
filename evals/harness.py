"""Run the evaluation, one saved record per run. Memory is off except in the memory comparison.
Nothing is ever approved or published, and the answer key is not read by the agent.

  python -m evals.harness plan                            runs, calls and cost (free)
  python -m evals.harness run main --stand-in             rehearsal with a stand-in model (free)
  python -m evals.harness run main --model gpt-5.5 --ceiling 20      PAID

Batches: practice, main, memory, baseline. Paid main, memory and baseline runs need the freeze
(evals/freeze.py) to match. Finished runs are skipped, so a stopped batch can be restarted. A run
that failed for infrastructure reasons is kept under failed/ and stops the batch.
"""
import argparse
import json
import logging
import os
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv
from langgraph.checkpoint.memory import InMemorySaver

from evals import freeze, memory_seed, selection
from evals.baseline import run_baseline
from evals.generate_experiments import TRUTH_PATH
from evals.standin import MODEL as STAND_IN, StandIn
from src import config
from src.agent.graph import build_graph, run_config, start_state
from src.llm import OpenAILLM
from src.security import redaction

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "evals" / "results"
BATCHES = ("practice", "main", "memory", "baseline")
# USD per million tokens (input, output), OpenAI's pricing page read 2026-12-01. Cached input is
# cheaper and is not counted, so costs here are slightly high.
PRICES = {"gpt-5.5": (5.00, 30.00)}
RUN_RESERVE = 0.60  # do not start a run that could cross the spending ceiling
# For the estimate only. Measured on 24 gpt-5.5 runs of 2026-11-30: dollars per model call (all
# runs together, and the dearest run's). Real calls were 0.97 of the stand-in's on the 15 runs of
# experiments still in the data; 1.25 allows for send-backs and extra looks. Baseline: a guess for
# one small call with hidden reasoning tokens.
PER_CALL, PER_CALL_HIGH, CALL_RATIO, CALL_RATIO_HIGH = 0.016, 0.022, 1.0, 1.25
BASELINE_COST, BASELINE_COST_HIGH = 0.015, 0.030


def folder(stand_in: bool) -> Path:
    return RESULTS / ("standin" if stand_in else "eval")


def record_path(base: Path, run: selection.Run) -> Path:
    return base / run.batch / f"{run.experiment}_r{run.repeat}_{run.condition}.json"


def failed_runs(base: Path) -> list[Path]:
    return sorted(base.glob("*/failed/*.json"))


def spent(base: Path) -> float:
    """Everything this folder's runs cost, failed ones included."""
    return sum(json.loads(p.read_text())["cost_usd"] for p in base.rglob("*.json"))


def _commit() -> str:
    def git(*args: str) -> str:
        return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True,
                              check=True).stdout.strip()

    return git("rev-parse", "--short", "HEAD") + ("+uncommitted" if git(
        "status", "--porcelain", "--", "src", "evals/*.py", "evals/seeds.json") else "")


def _memory(run: selection.Run, truth: dict, stand_in: bool) -> tuple[object, dict]:
    """A new, separate memory holding the history cases (and wrong ones where planned)."""
    from src.memory.store import DurableFirestoreStore

    stamp = datetime.now(timezone.utc).strftime("%m%d%H%M%S")
    prefix = f"eval_{'sim_' if stand_in else ''}{run.experiment}_{stamp}_"
    store = DurableFirestoreStore(os.environ["GCP_PROJECT_ID"], prefix)
    wrong = memory_seed.wrong_cases(truth, run.experiment)
    seeded = memory_seed.history(truth) + wrong
    memory_seed.seed(store, seeded)
    return store, {"memory_prefix": prefix, "cases_seeded": len(seeded),
                   "wrong_memory": wrong[0]["labels"] if wrong else None}


def execute(run: selection.Run, llm, truth: dict, stand_in: bool) -> dict:
    """Do one run and return everything the scorers and a reader of the trace need."""
    about, started = {}, time.monotonic()
    if run.condition == "baseline":
        final = run_baseline(llm, run.experiment)
    else:
        store, saver = None, None
        if run.condition == "on":
            store, about = _memory(run, truth, stand_in)
            saver = InMemorySaver()  # the run pauses for a review that never comes
            started = time.monotonic()  # seeding is not part of the investigation
        state = start_state(run.experiment)
        final = build_graph(llm, saver, store).invoke(state, run_config(state["run_id"]))
    keep = ("status", "verdict", "revisions", "events", "budget", "report", "prior_cases",
            "note_check", "run_id", "shown", "why")
    evidence = [{**e, "result": {k: v for k, v in e["result"].items() if k != "numbers"} | {
        "numbers": {k: v for k, v in e["result"]["numbers"].items() if k != "daily_difference"}}}
        for e in final.get("evidence", [])]
    budget = final["budget"]
    price_in, price_out = PRICES.get(getattr(llm, "model", ""), (0, 0))
    cost = (budget["tokens_in"] * price_in + budget["tokens_out"] * price_out) / 1e6
    return run._asdict() | about | {k: final[k] for k in keep if k in final} | {
        "evidence": evidence, "seconds": round(time.monotonic() - started, 1),
        "cost_usd": round(cost, 5), "model": getattr(llm, "model", STAND_IN)}


def failure(record: dict) -> str | None:
    """Why a run says nothing about the model (the service or a dependency failed), or None.
    What the model itself does badly is a result and is kept: an unreadable answer, running out
    of budget, reaching no conclusion."""
    if record["status"] == "error":  # our own code failed
        return "error"
    for event in record["events"]:
        service = event.get("kind") != "malformed"
        if event["type"] == "error" and record["status"] == "llm_error" and service:
            return f"model service: {event.get('kind')}"
        if event["type"] == "memory_unavailable" or (
                event["type"] == "quarantine_unavailable" and service):
            return event["type"]
    if record["condition"] == "on" and not any(e["type"] == "memory_read" for e in record["events"]):
        return "memory was not read"
    return None


def run_batch(batch: str, llm, truth: dict, stand_in: bool, ceiling: float,
              frozen: str | None) -> list[dict]:
    base, done = folder(stand_in), []
    commit = _commit()
    for run in selection.planned(batch, truth):
        path = record_path(base, run)
        if path.exists():
            continue
        if not stand_in and spent(base) + RUN_RESERVE > ceiling:
            raise SystemExit(f"stopping: ${spent(base):.2f} spent, ceiling ${ceiling}")
        record = execute(run, llm, truth, stand_in) | {
            "commit": commit, "frozen": frozen,
            "date": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        why = failure(record)
        if why:
            path = path.parent / "failed" / f"{path.stem}_{time.time_ns()}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(record, default=str) + "\n")
        done.append(record)
        print(f"{batch:8} {run.experiment} r{run.repeat} {run.condition:8} {record['status']:18} "
              f"{record['verdict']['trust']:15} calls={record['budget']['llm_calls']:2} "
              f"{record['seconds']:6}s  spent=${spent(base):.2f}", flush=True)
        if why:
            raise SystemExit(f"stopping: the last run failed ({why}); saved in {path}")
    return done


def estimate(truth: dict) -> list[dict]:
    """Runs and calls per batch. Expected calls come from a stand-in rehearsal, if there is one."""
    rows = []
    for batch in BATCHES:
        runs = selection.planned(batch, truth)
        baseline = batch == "baseline"
        known = [record_path(folder(True), r._replace(repeat=1)) for r in runs]
        calls = (len(runs) if baseline else
                 sum(json.loads(p.read_text())["budget"]["llm_calls"] for p in known)
                 if all(p.exists() for p in known) else None)
        row = {"batch": batch, "runs": len(runs), "most_calls": len(runs) * (
            2 if baseline else config.MAX_LLM_CALLS), "standin_calls": calls}
        if baseline:
            row |= {"calls": len(runs), "cost": len(runs) * BASELINE_COST,
                    "high": len(runs) * BASELINE_COST_HIGH}
        elif calls is not None:
            row |= {"calls": round(calls * CALL_RATIO),
                    "cost": calls * CALL_RATIO * PER_CALL,
                    "high": calls * CALL_RATIO_HIGH * PER_CALL_HIGH}
        rows.append(row)
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=("plan", "run"))
    parser.add_argument("batch", nargs="?", choices=BATCHES)
    parser.add_argument("--stand-in", action="store_true", help="free rehearsal, not a result")
    parser.add_argument("--model", choices=sorted(PRICES))
    parser.add_argument("--ceiling", type=float, help="most USD ever spent by paid evaluation runs")
    args = parser.parse_args()
    truth = json.loads(TRUTH_PATH.read_text())
    if args.command == "plan":
        for row in estimate(truth):
            print(row["batch"].ljust(9), {k: round(v, 2) if isinstance(v, float) else v
                                          for k, v in row.items() if k != "batch"})
        return
    if not args.batch or not (args.stand_in or (args.model and args.ceiling is not None)):
        parser.error("run needs a batch, and either --stand-in or both --model and --ceiling")
    load_dotenv(ROOT / ".env")
    os.environ.setdefault("CLOUDSDK_CONFIG", str(ROOT / ".gcloud"))
    redaction.install()
    logging.basicConfig(level=logging.ERROR)
    frozen = None
    if args.stand_in and freeze.FROZEN.exists():
        # Its answers would show how the final data looks before the real runs.
        raise SystemExit("stopping: the data is frozen, so the stand-in may not run on it")
    if not args.stand_in and args.batch != "practice":
        changed = freeze.differences()
        if changed:
            raise SystemExit(f"stopping: not frozen, or changed since the freeze: {changed}")
        frozen = freeze.frozen_id()
    llm = StandIn() if args.stand_in else OpenAILLM(args.model)
    done = run_batch(args.batch, llm, truth, args.stand_in, args.ceiling or 0.0, frozen)
    print(f"{args.batch}: {len(done)} runs, {sum(r['budget']['llm_calls'] for r in done)} calls, "
          f"${sum(r['cost_usd'] for r in done):.3f}"
          + (" (STAND-IN rehearsal, not results)" if args.stand_in else ""))


if __name__ == "__main__":
    main()
