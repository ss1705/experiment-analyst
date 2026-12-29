"""Check the evaluation's run rules: what runs, what is set aside, what is frozen. Free, no model.

Run: python -m evals.run_check          exit 0: all checks passed; 1: a check failed
"""
import json
import sys
import tempfile
from pathlib import Path
from unittest import mock

from evals import freeze, harness, memory_seed, selection
from evals.baseline import run_baseline
from evals.generate_experiments import TRUTH_PATH
from evals.score_check import check, results, run
from src.llm import LLMError, Reply


def rule_checks(truth: dict) -> None:
    plans = {b: selection.planned(b, truth) for b in harness.BATCHES}
    check("runs per batch", [len(plans[b]) for b in harness.BATCHES], [5, 75, 12, 59])
    chosen = selection.repeated(truth)
    check("eight different kinds repeated",
          [selection.kind(truth[e]) for e in chosen.values()], list(selection.KINDS))
    check("repeats are plain reported experiments",
          {(truth[e]["set"], truth[e]["look"]) for e in chosen.values()}, {("reported", None)})
    # If the lowest id of a kind looked suspicious, the next plain one must be taken.
    first = chosen["healthy, no effect"]
    moved = selection.repeated(truth | {first: truth[first] | {"look": "near_win"}})
    check("a look-alike is never repeated", moved["healthy, no effect"] != first, True)
    check("each repeated three times", sorted(
        r.repeat for r in plans["main"] if r.experiment == chosen["srm"]), [1, 2, 3])
    used = {r.experiment for p in plans.values() for r in p}
    check("history never evaluated", [e for e in used if truth[e]["set"] == "history"], [])
    check("memory only on held-out", {truth[r.experiment]["set"] for r in plans["memory"]},
          {"ablation"})
    check("every held-out experiment runs off and on", sorted(
        (r.condition for r in plans["memory"])), ["off"] * 6 + ["on"] * 6)
    six = selection.memory_experiments(truth)
    check("six held-out experiments, every label, all wrong-memory ones",
          (len(six), {truth[e]["labels"][0] for e in six} == {
              l for e in truth if truth[e]["set"] == "ablation" for l in truth[e]["labels"][:1]},
           set(selection.misleading(truth)) <= set(six)), (6, True, True))
    seeded = memory_seed.history(truth)
    check("history seeded with true answers", (len(seeded), all(
        c["labels"] == truth[c["exp_id"]]["labels"] for c in seeded)), (20, True))
    check("no held-out answer seeded",
          [c["exp_id"] for c in seeded if truth[c["exp_id"]]["set"] != "history"], [])
    wrong = {e: memory_seed.wrong_cases(truth, e) for e in
             {r.experiment for r in plans["memory"]}}
    given = {e: w for e, w in wrong.items() if w}
    check("three experiments get a wrong memory", len(given), 3)
    check("the wrong memory is wrong, and newer", all(
        c["labels"] != truth[e]["labels"] and c["created_at"] > seeded[0]["created_at"]
        and c["exp_id"] not in truth for e, w in given.items() for c in w), True)
    def failed(status="concluded", condition="off", **event):
        return harness.failure(run("inconclusive", [], status=status, condition=condition)
                               | {"events": [event] if event else []})

    check("a service failure is set aside", failed("llm_error", type="error", kind="server"),
          "model service: server")
    check("an unreadable answer is the model's result",
          (failed("llm_error", type="error", kind="malformed"), failed("bad_answer")), (None, None))
    check("our own crash is set aside", failed("error"), "error")
    check("a reader the model confused is a result",
          failed(type="quarantine_unavailable", kind="malformed"), None)
    check("unavailable memory is set aside", failed(type="memory_unavailable"),
          "memory_unavailable")
    check("a budget stop is a result", harness.failure(
        run("inconclusive", [], status="budget_exhausted")), None)
    check("an unavailable reader is set aside", harness.failure(
        run("trustworthy", [], events=("quarantine_unavailable",))), "quarantine_unavailable")
    check("memory-on without a memory read is set aside", harness.failure(
        run("trustworthy", [], condition="on")), "memory was not read")
    check("memory-on with a read counts", harness.failure(
        run("trustworthy", [], condition="on", events=("memory_read",))), None)


class OddBaseline:
    def __init__(self, args: dict) -> None:
        self.args = args

    def call(self, system, user, functions, force=None):
        check("baseline sees no id, note or check", any(w in user for w in (
            "exp_", "analyst", "flags")), False)
        return Reply(force, self.args, 1, 1)


class Unreachable:
    def call(self, *args, **kwargs):
        raise LLMError("timeout")


def file_checks(truth: dict) -> None:
    exp_id = selection.planned("baseline", truth)[0].experiment
    bad = run_baseline(OddBaseline({"verdict": "yes", "causes": []}), exp_id)
    check("odd baseline answer is marked", (bad["status"], bad["verdict"]["trust"]),
          ("bad_answer", "inconclusive"))
    fine = run_baseline(OddBaseline({"verdict": "trust", "causes": ["srm"]}), exp_id)
    check("causes only with do not trust", fine["verdict"]["labels"], ["genuine"])
    down = run_baseline(Unreachable(), exp_id)
    check("a baseline call that fails is recorded, not crashed",
          (down["status"], down["events"][0]["kind"]), ("llm_error", "timeout"))
    with tempfile.TemporaryDirectory() as folder:
        base, frozen = Path(folder), Path(folder) / "frozen.json"
        (base / "main" / "failed").mkdir(parents=True)
        for name in ("main/a.json", "main/failed/b.json"):
            (base / name).write_text('{"cost_usd": 0.5}')
        check("failed runs count as spent", harness.spent(base), 1.0)
        with mock.patch.object(freeze, "FROZEN", frozen):
            check("unfrozen is reported", freeze.differences(), ["nothing is frozen yet"])
            now = freeze.current()
            frozen.write_text(json.dumps({"hashes": now}))
            check("matching freeze", freeze.differences(), [])
            frozen.write_text(json.dumps({"hashes": now | {"src/agent/prompts.py": "0"}}))
            check("a changed prompt is reported", freeze.differences(), ["src/agent/prompts.py"])
    failed_run_checks(truth)
    check("scorers and runner are in the freeze", all(f in now for f in (
        "evals/scoring.py", "evals/metrics.py", "evals/harness.py", "src/agent/prompts.py",
        "database content", "answer key")), True)


def failed_run_checks(truth: dict) -> None:
    """A failed run stops the batch, is kept where the summary counts it, and is run again."""
    def made(status):
        def execute(planned, *_):
            return planned._asdict() | run("trustworthy", [], status=status)
        return execute

    with tempfile.TemporaryDirectory() as folder, \
            mock.patch.object(harness, "RESULTS", Path(folder)), \
            mock.patch("builtins.print"):
        base = harness.folder(True)
        stopped = False
        with mock.patch.object(harness, "execute", made("error")):
            try:
                harness.run_batch("practice", None, truth, True, 0.0, None)
            except SystemExit:
                stopped = True
        saved = (stopped, len(harness.failed_runs(base)), len(list(base.glob("practice/*.json"))))
        with mock.patch.object(harness, "execute", made("concluded")):
            again = harness.run_batch("practice", None, truth, True, 0.0, None)
            third = harness.run_batch("practice", None, truth, True, 0.0, None)
        with mock.patch.object(harness, "execute", made("concluded")):
            try:
                harness.run_batch("main", None, truth, False, 0.5, None)
                capped = False
            except SystemExit:
                capped = not harness.record_path(
                    harness.folder(False), selection.planned("main", truth)[0]).exists()
    check("a failed run stops the batch and is set aside", saved, (True, 1, 0))
    check("a restart runs only what is missing", (len(again), len(third)), (5, 0))
    check("no paid run starts inside the reserve of the ceiling", capped, True)


def main() -> int:
    truth = json.loads(TRUTH_PATH.read_text())
    rule_checks(truth)
    file_checks(truth)
    print(f"{sum(results)} of {len(results)} checks passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
