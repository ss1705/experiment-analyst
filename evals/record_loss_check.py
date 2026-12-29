"""Lost records and real effects that move the events a test does not measure: build new data from
a seed, run it with and without the unmeasured-event check (stand-in model, free) and print the
counts reported in evaluation_report.md.
  python -m evals.record_loss_check <seed>        for example 910000"""
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path

from evals.generate_experiments import build_database
from evals.record_loss_sets import DAY_STRETCHES, DECISION_BASE, REPEAT_BASE, decision_plans, record_loss_plans
from evals.scoring import score_verdict

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / "spikes" / "record_loss"
SETS = {"t1": "30% of the new design's events lost at random",
        "t2": "30% of the old design's events lost at random",
        "t3": "70% loss on one platform or a few days",
        "t4": "healthy", "t5": "real raise in both events, every user",
        "t5b": "real raise in both events, one platform",
        "t6": "the four planted problem types and two-cause cases"}
VERDICTS = {"trustworthy": "TRUST", "inconclusive": "CANNOT TELL", "not_trustworthy": "DO NOT TRUST"}


def _run(database: Path, truth: Path, out: Path, *flags: str) -> dict:
    subprocess.run([sys.executable, "-m", "evals.record_loss_run", database, truth, out, *flags],
                   cwd=ROOT, check=True, capture_output=True)
    return json.loads(out.read_text())


def _correct(row: dict, answer: dict) -> bool:
    clear = row["headline"] in ("treatment_higher", "treatment_lower")
    return score_verdict(answer["labels"], answer["true_effect"], clear, row)["correct"]


def _expected_slice(index: int) -> str:
    if index < 4:
        return f"platform {('ios', 'android', 'web')[index // 2]}"
    return "days {} to {}".format(*DAY_STRETCHES[index - 4])


def _overlaps(found: str, expected: str) -> bool:
    """A platform must be named exactly; a run of days must share most of the planted days."""
    if not expected.startswith("days") or not found.startswith("days"):
        return found == expected
    a, b = (set(range(int(s.split()[1]), int(s.split()[3]) + 1)) for s in (found, expected))
    return len(a & b) * 2 >= len(b)


def report(truth: dict, with_check: dict, without: dict) -> list[str]:
    lines = []
    for name, words in SETS.items():
        ids = sorted(e for e, a in truth.items() if a["set"] == name)
        lines.append(f"\n{words} ({len(ids)})")
        for label, rows in (("with the check", with_check), ("without it", without)):
            counts = Counter(VERDICTS[rows[e]["trust"]] for e in ids)
            line = f"  {label:15} " + ", ".join(f"{v} {counts[v]}" for v in VERDICTS.values())
            if name in ("t4", "t6"):
                line += f" | correct {sum(_correct(rows[e], truth[e]) for e in ids)}"
            lines.append(line)
        if name == "t3":
            right = sum(with_check[e]["labels"] == ["logging_bug"] and any(
                s["located"] and _overlaps(s["slice"], _expected_slice(truth[e]["index"]))
                for s in with_check[e]["slices"]) for e in ids)
            lines.append(f"  planted place located and logging bug named: {right} of {len(ids)}")
        if name == "t4":
            lines.append(f"  the check raised its flag on {sum(with_check[e]['other_differs'] for e in ids)} of {len(ids)}")
        if name in ("t5", "t5b"):
            wrong = sum("logging_bug" in with_check[e]["labels"] for e in ids)
            lines.append(f"  wrongly called a logging bug: {wrong} of {len(ids)}")
    return lines


def main() -> None:
    seed = int(sys.argv[1])
    work = WORK / str(seed)
    work.mkdir(parents=True, exist_ok=True)
    database, truth_path = work / "data.duckdb", work / "truth.json"
    if not database.exists():
        plans = decision_plans(seed) if seed in (DECISION_BASE, REPEAT_BASE) else record_loss_plans(seed)
        build_database(plans, database, truth_path)
    truth = json.loads(truth_path.read_text())
    with_check = _run(database, truth_path, work / "with.json")
    without = _run(database, truth_path, work / "without.json", "--without-check")
    print(f"seed {seed}: {len(truth)} experiments; stand-in model; no paid calls")
    print("\n".join(report(truth, with_check, without)))


if __name__ == "__main__":
    main()
