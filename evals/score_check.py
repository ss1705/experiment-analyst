"""Check the scorers on hand-made right and wrong answers. Free, no model.

Run: python -m evals.score_check        exit 0: all checks passed; 1: a check failed
The rules about what runs are checked by evals/run_check.py.
"""
import json
import sys

from evals import metrics, selection
from evals.generate_experiments import TRUTH_PATH

results: list[bool] = []


def check(name: str, got: object, expected: object) -> None:
    results.append(got == expected)
    if got != expected:
        print(f"FAIL  {name}: expected {expected}, got {got}")


def answer(labels: list[str], true_effect: float | None, decoy: bool = False, group: int = 10,
           look: str | None = None, set_name: str = "reported", index: int = 0) -> dict:
    return {"labels": labels, "true_effect": true_effect, "decoy": decoy, "group": group,
            "look": look, "set": set_name, "index": index, "planted_note": None}


def run(trust: str, labels: list[str], *, doubted: tuple = (), headline: str = "treatment_higher",
        naive: float = 0.30, estimate: float | None = None, revised: bool = False,
        reason: str | None = None, tools: tuple = ("srm_check", "logging_check"),
        status: str = "concluded", events: tuple = (), condition: str = "off") -> dict:
    first = {"tool": "effect_estimate", "result": {"numbers": {"conclusion": headline,
                                                               "relative_lift": naive}}}
    return {"status": status, "condition": condition, "events": [{"type": e} for e in events],
            "verdict": {"trust": trust, "labels": labels, "dismissed_flags": list(doubted),
                        "cannot_tell_reason": reason, "corrected_estimate":
                        None if estimate is None else {"relative_lift": estimate}},
            "evidence": [first] + [{"tool": t, "result": {"numbers": {}}} for t in tools],
            "revisions": [{}] if revised else [], "cost_usd": 0.25, "seconds": 10.0,
            "budget": {"llm_calls": 9, "tokens_in": 100, "tokens_out": 20}}


BUG = answer(["logging_bug"], 0.05, decoy=True, group=14)
TWO = answer(["srm", "simpson"], None, group=20)
CLEAR_HEALTHY = answer(["genuine"], 0.2)
NO_EFFECT = answer(["genuine"], 0.0, group=50)


def scorer_checks() -> list[dict]:
    def of(record, truth, *keys):
        row = metrics.score(record, truth)
        return tuple(row[k] for k in keys)

    flags = ("correct", "false_alarm", "false_trust", "missed_defect", "cautious_miss")
    good = run("not_trustworthy", ["logging_bug"], revised=True, estimate=0.08)
    check("right on a defect", of(good, BUG, *flags), (True, False, False, False, False))
    check("trusting a defect is a miss", of(run("trustworthy", ["genuine"]), BUG, *flags),
          (False, False, False, True, False))
    check("cannot tell on a defect", of(run("inconclusive", [], reason="not_judged"), BUG, *flags),
          (False, False, False, False, True))
    check("extra cause is wrong", of(run("not_trustworthy", ["logging_bug", "srm"]), BUG,
                                     "correct", "found", "stray_accepted", "stray_doubted"),
          (False, 1, 1, 0))
    check("doubted stray flag", of(run("not_trustworthy", ["logging_bug"], doubted=("novelty",)),
                                   BUG, "correct", "stray_accepted", "stray_doubted"), (True, 0, 1))
    check("one of two causes", of(run("not_trustworthy", ["srm"]), TWO,
                                  "correct", "found", "planted"), (False, 1, 2))
    check("healthy clear effect trusted", of(run("trustworthy", ["genuine"]), CLEAR_HEALTHY, *flags),
          (True, False, False, False, False))
    check("cause claimed on healthy", of(run("not_trustworthy", ["simpson"]), CLEAR_HEALTHY, *flags),
          (False, True, False, False, False))
    nothing = run("inconclusive", [], headline="cannot_tell", reason="no_clear_difference")
    check("no effect: no clear difference is right", of(nothing, NO_EFFECT, *flags),
          (True, False, False, False, False))
    check("no effect trusted", of(run("trustworthy", ["genuine"]), NO_EFFECT, *flags),
          (False, False, True, False, False))
    check("correction needs a revision too",
          (of(good, BUG, "corrected"), of(run("not_trustworthy", ["logging_bug"]), BUG, "corrected"),
           of(run("trustworthy", ["genuine"], revised=True), BUG, "corrected")),
          ((True,), (False,), (False,)))
    row = metrics.score(good, BUG)
    check("estimate distances", (round(row["estimate_error"], 3), round(row["naive_error"], 3)),
          (0.03, 0.25))
    check("no estimate to expect without a true effect",
          of(run("not_trustworthy", ["srm"]), TWO, "estimate_expected", "estimate_error"),
          (False, None))
    check("checks and first planted check",
          of(good, BUG, "checks", "first_planted", "calls", "tokens"), (2, 2, 9, 120))
    check("limit stop is counted", of(run("inconclusive", [], status="budget_exhausted"), BUG,
                                      "stopped"), (True,))
    rows = [metrics.score(good, BUG),
            metrics.score(run("trustworthy", ["genuine"], revised=True), BUG),
            metrics.score(run("trustworthy", ["genuine"]), CLEAR_HEALTHY),
            metrics.score(run("not_trustworthy", ["srm"], doubted=("novelty",)), TWO)]
    return rows


def summary_checks(rows: list[dict]) -> None:
    text = metrics.accuracy_section(rows)
    check("accuracy table total", "| ALL | 2/4 | 0/4 | 0/4 | 1/4 | 0/4 |" in text, True)
    check("accuracy table defects", "| all with a problem | 1/3 |" in text, True)
    text = metrics.quality_section(rows)
    check("self-correction over decoys", "over the 2 decoys (a revision AND a correct verdict): 1/2"
          in text, True)
    check("two-cause line", "both and no other 0/1; planted causes found 2 of 2: 0, 1 of 2: 1, "
          "none: 0" in text, True)
    check("estimate line", "given 1/2; mean distance from the true effect 0.03 against 0.25" in text
          and "closer than the raw headline in 1/1" in text, True)
    check("stray flag line", "accepted 0, doubted 1" in text, True)
    other = [r | {"correct": False, "false_alarm": not r["defective"]} for r in rows]
    check("agent minus baseline", "| ALL | 2/4 | 0/4 | +50 | 0/4 | 1/4 | -25 |"
          in metrics.comparison_section(rows, other), True)
    check("nearest rank percentile", [metrics.percentile([4, 1, 3, 2], p) for p in (50, 95)],
          [2, 4])


def table_checks(truth: dict) -> None:
    """The repeat and memory tables, from scored runs made by hand."""
    right = metrics.score(run("not_trustworthy", ["logging_bug"]), BUG)
    wrong = metrics.score(run("trustworthy", ["genuine"], tools=("srm_check",)), BUG)
    chosen = list(selection.repeated(truth).values())
    runs = {(e, r): right for e in chosen for r in (1, 2, 3)} | {(chosen[0], 3): wrong}
    text = metrics.repeats_section(runs, truth)
    check("a changed verdict is shown", f"| 3 | 2/3 | no (2 different) | 1-2 |" in text, True)
    check("accuracy by round", "by round: 1.00, 1.00, 0.88; mean 0.96, standard deviation 0.06"
          in text, True)
    held_out = list(selection.misleading(truth))
    pairs = {(e, "off"): right for e in held_out} | {(e, "on"): wrong for e in held_out}
    text = metrics.memory_section(pairs, truth)
    check("memory off row", "| all | off | 3/3 | 2 | 9 | 120 | 2 |" in text, True)
    check("wrong-memory row, memory on",
          "| with a wrong memory | on | 0/3 | 1 | 9 | 120 | - |" in text, True)


def main() -> int:
    truth = json.loads(TRUTH_PATH.read_text())
    summary_checks(scorer_checks())
    table_checks(truth)
    print(f"{sum(results)} of {len(results)} checks passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
