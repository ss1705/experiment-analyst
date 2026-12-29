"""Every number in the evaluation report, computed from the saved run records (PLANNING 5.2).

Run: python -m evals.metrics [--stand-in]      writes results/<folder>/summary.md (free)
"""
import argparse
import json
import math
import statistics

from evals import selection
from evals.generate_experiments import TRUTH_PATH
from evals.harness import failed_runs, folder, record_path
from evals.scoring import CLEAR, score_verdict
from src.agent.rules import CAUSES

DEFECT_KINDS = ("srm", "simpson", "novelty", "logging_bug", "two causes",
                "two causes, one hiding the other")
LOOK_ALIKE = "healthy, looks suspicious"


def group(answer: dict) -> str:
    return LOOK_ALIKE if answer["look"] and answer["labels"] == ["genuine"] else selection.kind(answer)


def score(record: dict, answer: dict) -> dict:
    """One run against the answer key."""
    evidence, verdict, budget = record["evidence"], record["verdict"], record["budget"]
    headline = evidence[0]["result"]["numbers"] if evidence else {}
    truth = set(answer["labels"]) - {"genuine"}
    claimed = set(verdict["labels"]) - {"genuine"}
    raised = claimed | set(verdict.get("dismissed_flags", []))
    estimate = (verdict.get("corrected_estimate") or {}).get("relative_lift")
    naive, real = headline.get("relative_lift"), answer["true_effect"]
    correctable = bool(truth) and real is not None and naive is not None
    checks = evidence[1:]
    finds = {CAUSES[c][0] for c in truth}
    scored = score_verdict(answer["labels"], real, headline.get("conclusion") in CLEAR, verdict)
    return scored | {
        "group": group(answer), "defective": bool(truth), "decoy": bool(answer["decoy"]),
        "trust": verdict["trust"], "claimed": sorted(claimed),
        "found": len(claimed & truth), "planted": len(truth),
        "stray_accepted": len(claimed - truth), "stray_doubted": len(raised - claimed - truth),
        "revised": bool(record["revisions"]),
        "corrected": scored["correct"] and bool(record["revisions"]),
        "estimate_expected": correctable,
        "estimate_error": abs(estimate - real) if correctable and estimate is not None else None,
        "naive_error": abs(naive - real) if correctable else None,
        "checks": len(checks),
        "first_planted": next((n for n, e in enumerate(checks, 1) if e["tool"] in finds), None),
        "calls": budget["llm_calls"], "tokens": budget["tokens_in"] + budget["tokens_out"],
        "cost": record["cost_usd"], "seconds": record["seconds"],
        "stopped": record["status"] in ("budget_exhausted", "no_conclusion"),
    }


def share(rows: list[dict], key: str) -> str:
    return f"{sum(bool(r[key]) for r in rows)}/{len(rows)}"


def mean(values: list) -> str:
    kept = [v for v in values if v is not None]
    return f"{statistics.mean(kept):.3g}" if kept else "-"


def percentile(values: list[float], p: int) -> float:
    """Nearest rank: an observed value, never an interpolation."""
    ordered = sorted(values)
    return ordered[max(math.ceil(p / 100 * len(ordered)) - 1, 0)]


def table(head: list[str], rows: list[list]) -> str:
    lines = [head, ["---"] * len(head), *rows]
    return "\n".join("| " + " | ".join(str(c) for c in line) + " |" for line in lines)


def grouped(rows: list[dict]) -> list[tuple[str, list[dict]]]:
    """Every reporting group that has runs, ending with the totals."""
    order = ["healthy, real effect", "healthy, no effect", LOOK_ALIKE, *DEFECT_KINDS]
    sets = [(g, [r for r in rows if r["group"] == g]) for g in order]
    sets += [("all healthy", [r for r in rows if not r["defective"]]),
             ("all with a problem", [r for r in rows if r["defective"]]), ("ALL", rows)]
    return [(name, some) for name, some in sets if some]


def accuracy_section(rows: list[dict]) -> str:
    body = [[name, share(some, "correct"), share(some, "false_alarm"), share(some, "false_trust"),
             share(some, "missed_defect"), share(some, "cautious_miss")]
            for name, some in grouped(rows)]
    return table(["group", "correct", "false alarm", "false trust", "missed (said trust)",
                  "cautious miss (cannot tell)"], body)


def comparison_section(agent: list[dict], baseline: list[dict]) -> str:
    """Agent minus baseline, in percentage points, on the same groups."""
    other = dict(grouped(baseline))
    body = []
    for name, some in grouped(agent):
        cells = [name]
        for key in ("correct", "false_alarm"):
            ours = 100 * sum(r[key] for r in some) / len(some)
            theirs = 100 * sum(r[key] for r in other[name]) / len(other[name])
            cells += [share(some, key), share(other[name], key), f"{ours - theirs:+.0f}"]
        body.append(cells)
    return table(["group", "agent correct", "baseline correct", "difference (points)",
                  "agent false alarm", "baseline false alarm", "difference (points)"], body)


def quality_section(rows: list[dict]) -> str:
    decoys = [r for r in rows if r["decoy"]]
    defective = [r for r in rows if r["defective"]]
    two = [r for r in rows if r["planted"] == 2]
    needing = [r for r in rows if r["estimate_expected"]]
    given = [r for r in needing if r["estimate_error"] is not None]
    closer = [r for r in given if r["estimate_error"] < r["naive_error"]]
    return "\n".join((
        f"- Self-correction, over the {len(decoys)} decoys (a revision AND a correct verdict): "
        f"{share(decoys, 'corrected')}. Accuracy on all {len(defective)} with a problem: "
        f"{share(defective, 'correct')} (the two overlap).",
        f"- Two causes: both and no other {share(two, 'correct')}; planted causes found "
        f"2 of 2: {sum(r['found'] == 2 for r in two)}, 1 of 2: {sum(r['found'] == 1 for r in two)}, "
        f"none: {sum(r['found'] == 0 for r in two)}.",
        f"- Corrected estimate: given {len(given)}/{len(needing)}; mean distance from the true "
        f"effect {mean([r['estimate_error'] for r in given])} against "
        f"{mean([r['naive_error'] for r in given])} for the raw headline on the same runs; closer "
        f"than the raw headline in {len(closer)}/{len(given)}.",
        f"- Flags for problems that were not planted: accepted "
        f"{sum(r['stray_accepted'] for r in rows)}, doubted {sum(r['stray_doubted'] for r in rows)}.",
        f"- Runs stopped by a limit: {share(rows, 'stopped')}."))


def cost_section(rows: list[dict]) -> str:
    groups = sorted({r["group"] for r in rows})
    body = []
    for name, some in [(g, [r for r in rows if r["group"] == g]) for g in groups] + [("ALL", rows)]:
        body.append([name, len(some), mean([r["calls"] for r in some]),
                     mean([r["tokens"] for r in some]), mean([r["cost"] for r in some]),
                     percentile([r["seconds"] for r in some], 50),
                     percentile([r["seconds"] for r in some], 95)])
    return table(["group", "runs", "calls", "tokens", "USD", "seconds p50", "seconds p95"], body)


def repeats_section(runs: dict, truth: dict) -> str:
    body = []
    for name, exp_id in selection.repeated(truth).items():
        done = [runs[exp_id, r] for r in range(1, selection.REPEATS + 1) if (exp_id, r) in runs]
        verdicts = {(r["trust"], tuple(r["claimed"])) for r in done}
        body.append([exp_id, name, len(done), share(done, "correct"),
                     "yes" if len(verdicts) == 1 else f"no ({len(verdicts)} different)",
                     "-".join(str(f(r["checks"] for r in done)) for f in (min, max))
                     if done else "-"])
    complete = [[runs[e, r] for e in selection.repeated(truth).values() if (e, r) in runs]
                for r in range(1, selection.REPEATS + 1)]
    rates = [sum(r["correct"] for r in some) / len(some) for some in complete if some]
    spread = (f"Accuracy over these experiments by round: {', '.join(f'{x:.2f}' for x in rates)}; "
              f"mean {statistics.mean(rates):.2f}, standard deviation {statistics.pstdev(rates):.2f}."
              if rates else "")
    return table(["experiment", "kind", "runs", "correct", "same verdict", "checks (min-max)"],
                 body) + "\n\n" + spread


def memory_section(rows: dict, truth: dict) -> str:
    ids = sorted({e for e, _ in rows})
    wrong = selection.misleading(truth)
    body = []
    for name, chosen in (("all", ids), ("with a wrong memory", [e for e in ids if e in wrong])):
        for condition in ("off", "on"):
            some = [rows[e, condition] for e in chosen if (e, condition) in rows]
            if some:
                body.append([name, condition, share(some, "correct"), mean([r["checks"] for r in some]),
                             mean([r["calls"] for r in some]), mean([r["tokens"] for r in some]),
                             mean([r["first_planted"] for r in some])])
    detail = [[e, "+".join(truth[e]["labels"]), wrong.get(e, "-"),
               *[f"{rows[e, c]['trust']} {rows[e, c]['claimed']} ({rows[e, c]['checks']} checks)"
                 if (e, c) in rows else "missing" for c in ("off", "on")]] for e in ids]
    return (table(["experiments", "memory", "correct", "checks", "calls", "tokens",
                   "position of first check on a planted cause"], body)
            + "\n\nEach experiment ran once per condition, so a small difference could be chance.\n\n"
            + table(["experiment", "truth", "wrong memory says", "memory off", "memory on"], detail))


def load(stand_in: bool, batch: str, truth: dict) -> tuple[list[tuple], list[dict], int]:
    """(scored runs with their plan, raw records, planned runs without a record)."""
    base, scored, raw, missing = folder(stand_in), [], [], 0
    for run in selection.planned(batch, truth):
        path = record_path(base, run)
        if not path.exists():
            missing += 1
            continue
        record = json.loads(path.read_text())
        raw.append(record)
        scored.append((run, score(record, truth[run.experiment])))
    return scored, raw, missing


def report(stand_in: bool, truth: dict) -> str:
    data = {b: load(stand_in, b, truth) for b in ("main", "baseline", "memory")}
    records = [r for _, raw, _ in data.values() for r in raw]
    if not records:
        raise SystemExit("no saved runs")
    stamps = {(r["model"], r["frozen"]) for r in records}
    if len(stamps) > 1:
        raise SystemExit(f"runs from different models or freezes cannot be mixed: {stamps}")
    failed = len(failed_runs(folder(stand_in)))
    parts = [
        "# STAND-IN REHEARSAL - NOT RESULTS" if stand_in else "# Evaluation summary",
        f"Model {records[0]['model']}; freeze {records[0]['frozen']}; code "
        f"{sorted({r['commit'] for r in records})}; runs dated {min(r['date'] for r in records)} to "
        f"{max(r['date'] for r in records)}; failed runs set aside: {failed}.",
        "Planned runs without a record: " + ", ".join(f"{b} {m}" for b, (_, _, m) in data.items())]
    main_runs = {(run.experiment, run.repeat): s for run, s in data["main"][0]}
    first = [s for run, s in data["main"][0]
             if run.repeat == 1 and truth[run.experiment]["set"] == "reported"]
    if first:
        parts += [f"## Agent, memory off: first run of {len(first)} reported experiments",
                  accuracy_section(first), quality_section(first), "## Cost and time",
                  cost_section(first), "## Repeated experiments", repeats_section(main_runs, truth)]
    adaptive = [[run.experiment, "+".join(truth[run.experiment]["labels"]), s["trust"],
                 s["claimed"], s["correct"], s["checks"]] for run, s in data["main"][0]
                if truth[run.experiment]["set"] == "adaptive"]
    if adaptive:
        parts += ["## Adaptive experiments (separate group)", table(
            ["experiment", "truth", "verdict", "causes", "correct", "checks"], adaptive)]
    simple = [s for run, s in data["baseline"][0] if truth[run.experiment]["set"] == "reported"]
    if simple and len(simple) == len(first):  # only like with like
        parts += ["## Agent against the one-call baseline", comparison_section(first, simple),
                  "**Baseline, every outcome**", accuracy_section(simple)]
    paired = {(run.experiment, run.condition): s for run, s in data["memory"][0]}
    if paired:
        parts += ["## Memory comparison", memory_section(paired, truth)]
    return "\n\n".join(parts) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--stand-in", action="store_true")
    args = parser.parse_args()
    text = report(args.stand_in, json.loads(TRUTH_PATH.read_text()))
    (folder(args.stand_in) / "summary.md").write_text(text)
    print(text)


if __name__ == "__main__":
    main()
