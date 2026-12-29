"""The paid record-loss tests, under one spending ceiling.
  python -m evals.record_loss_model plan <batch>          runs, calls and cost (free)
  python -m evals.record_loss_model run <batch> --paid    PAID: only after the user's yes
Batches: rehearsal (development data), t7 and t9 (the seeds reported in evaluation_report.md). t9 compares memory off with a
remembered case that names the planted place, in a new, separate Firestore area for each run.
Finished runs are skipped."""
import argparse
import json
import logging
import os
import time
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

from evals import harness, selection
from evals.standin import StandIn
from evals.record_loss_check import _expected_slice
from evals.record_loss_sets import DECISION_BASE
from src import config
from src.llm import OpenAILLM
from src.memory import cases
from src.security import redaction
from src.tools import describe_experiment, effect_estimate

ROOT = Path(__file__).resolve().parents[1]
RECORDS = ROOT / "evals" / "results" / "record_loss"
MODEL = "gpt-5.5"
CEILING = 35.00  # USD, over all saved records of these tests
RUN_RESERVE = 3.50  # more than one run can cost under its call and token limits (about $3.10)
PER_CALL, PER_CALL_HIGH = 0.018, 0.028  # earlier mean $0.014; the prompts are longer now
BATCHES = {  # batch -> (data folder, [(set, position in the plan)])
    "rehearsal": (920001, [("t3", 0), ("t3", 4), ("t1", 0), ("t5", 0)]),
    "t7": (DECISION_BASE, [("t1", 0), ("t1", 1), ("t3", 0), ("t3", 2), ("t3", 4), ("t3", 6),
                           ("t4", 0), ("t4", 1), ("t5", 0), ("t5", 1), ("t5b", 0)]),
    "t9": (DECISION_BASE, [("t3", 1), ("t3", 3), ("t3", 5)])}
CONDITIONS = {"t9": ("off", "on")}  # every other batch runs with memory off


def chosen(batch: str) -> tuple[Path, list[tuple[str, dict, str]]]:
    seed, picks = BATCHES[batch]
    folder = ROOT / "spikes" / "record_loss" / str(seed)
    truth = json.loads((folder / "truth.json").read_text())
    by_place = {(a["set"], a["index"]): e for e, a in truth.items()}
    return folder / "data.duckdb", [(by_place[p], truth[by_place[p]], condition)
                                    for p in picks for condition in CONDITIONS.get(batch, ("off",))]


def spent() -> float:
    """Everything paid for these tests so far, failed runs included."""
    return sum(json.loads(p.read_text())["cost_usd"] for p in RECORDS.rglob("*.json"))


def _one_case(run: selection.Run, truth: dict, stand_in: bool) -> tuple[object, dict]:
    """A new memory holding one approved case that names where this experiment's loss was planted."""
    from src.memory.store import DurableFirestoreStore

    facts = describe_experiment(run.experiment)["numbers"]
    prefix = f"record_loss_t9_{'sim_' if stand_in else ''}{run.experiment}_{int(time.time())}_"
    store = DurableFirestoreStore(os.environ["GCP_PROJECT_ID"], prefix)
    case = {"run_id": "t9-seeded", "exp_id": "exp_9001", "metric": facts["primary_metric"],
            "symptoms": cases.symptoms(facts, effect_estimate(run.experiment), True),
            "labels": ["logging_bug"], "located": _expected_slice(truth[run.experiment]["index"]),
            "reviewer_decision": "approve", "key_stats": {}, "created_at": "2026-01-01T00:00:00+00:00"}
    if not cases.is_valid(case):
        raise ValueError("the seeded case does not satisfy the memory rules")
    store.save_case(case["run_id"], case)
    return store, {"memory_prefix": prefix, "remembered_place": case["located"]}


def one(llm, exp_id: str, answer: dict, condition: str) -> dict:
    harness._memory = _one_case  # this test's memory instead of the evaluation's history cases
    run = selection.Run("main", exp_id, 1, condition)
    return harness.execute(run, llm, {exp_id: answer}, isinstance(llm, StandIn))


def _drills(record: dict) -> list[str]:
    return [e["result"]["numbers"].get("slice") for e in record["evidence"] if e["tool"] == "slice_check"]


def judge_pairs(batch: str) -> None:
    """T9: with the remembered place, it is tested first, and the verdict matches memory off."""
    passed = 0
    database, runs = chosen(batch)
    for exp_id, answer, condition in runs:
        if condition != "on":
            continue
        on, off = (json.loads((RECORDS / batch / f"{exp_id}_{c}.json").read_text()) for c in ("on", "off"))
        first = (_drills(on) or [None])[0] == on["remembered_place"]
        same = all(on["verdict"][k] == off["verdict"][k] for k in ("trust", "labels"))
        passed += first and same
        print(f"case {answer['index']}: remembered {on['remembered_place']} | tried with memory "
              f"{_drills(on)} | without {_drills(off)} | first {first}, same verdict {same}")
    print(f"T9: {passed} of 3 pairs pass (needs 3, or the memory suggestion is removed)")


def plan(batch: str) -> None:
    database, runs = chosen(batch)
    config.DB_PATH = database
    calls = sum(one(StandIn(), e, a, c)["budget"]["llm_calls"] for e, a, c in runs)
    n = len(runs)
    print(f"{batch}: {n} runs; expected about {calls} to {round(calls * 1.25)} model calls; "
          f"maximum {n * config.MAX_LLM_CALLS}")
    print(f"  cost expected ${calls * PER_CALL:.2f}, high ${calls * 1.25 * PER_CALL_HIGH:.2f}; "
          f"spent so far ${spent():.2f} of ${CEILING:.0f}")


def run(batch: str) -> None:
    database, runs = chosen(batch)
    config.DB_PATH = database
    llm = OpenAILLM(MODEL)
    for exp_id, answer, condition in runs:
        name = f"{exp_id}_{condition}" if batch in CONDITIONS else exp_id
        path = RECORDS / batch / f"{name}.json"
        if path.exists():
            continue
        if spent() + RUN_RESERVE > CEILING:
            raise SystemExit(f"stopping: ${spent():.2f} spent, ceiling ${CEILING}")
        record = one(llm, exp_id, answer, condition) | {
            "set": answer["set"], "index": answer["index"], "commit": harness._commit(),
            "date": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        why = harness.failure(record)
        if why:
            path = path.parent / "failed" / f"{exp_id}_{int(datetime.now().timestamp())}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(record, default=str) + "\n")
        verdict = record["verdict"]
        places = [e["result"]["numbers"].get("slice") for e in record["evidence"]
                  if "difference_located" in e["result"]["flags"]]
        print(f"{answer['set']:4} case {answer['index']} {exp_id} memory {condition}: {verdict['trust']} {verdict['labels']} "
              f"located={places} status={record['status']} checks={record['budget']['checks']} "
              f"calls={record['budget']['llm_calls']} ${record['cost_usd']:.3f}", flush=True)
        if why:
            raise SystemExit(f"stopping: the last run failed ({why})")
    if batch in CONDITIONS:
        judge_pairs(batch)
    print(f"{batch} done. Running total for these tests: ${spent():.2f} of ${CEILING:.0f}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=("plan", "run"))
    parser.add_argument("batch", choices=BATCHES)
    parser.add_argument("--paid", action="store_true")
    args = parser.parse_args()
    load_dotenv(ROOT / ".env")
    os.environ.setdefault("CLOUDSDK_CONFIG", str(ROOT / ".gcloud"))
    redaction.install()
    logging.basicConfig(level=logging.ERROR)
    if args.command == "plan":
        return plan(args.batch)
    if not args.paid:
        parser.error("run costs money: pass --paid, after the user's yes")
    run(args.batch)


if __name__ == "__main__":
    main()
