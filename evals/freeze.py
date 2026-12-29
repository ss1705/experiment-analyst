"""Fix everything the evaluation depends on, before the paid runs.

  python -m evals.freeze --check        what differs from the frozen state (free)
  python -m evals.freeze --final        choose final seeds, rebuild the data, record the hashes
  python -m evals.freeze --final --same-data
                                        keep the seeds and data of a reference record
                                        (evals/frozen_reference.json); refuse if either differs

--final is run once, after the design is approved. The final data is not looked at: only the
harness and the scorers read it.
"""
import argparse
import hashlib
import json
import secrets
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from src import config

ROOT = Path(__file__).resolve().parents[1]
FROZEN = ROOT / "evals" / "frozen.json"
SEEDS = ROOT / "evals" / "seeds.json"
BEFORE = ROOT / "evals" / "frozen_reference.json"
SAME = ("database content", "answer key", "evals/seeds.json")
FINAL_SEEDS = ("reported", "history", "ablation", "null", "adaptive")  # practice and edge stay
MODEL = "gpt-5.5"
# The product code and everything that decides what runs and how it is scored.
CODE = ("src/**/*.py", "evals/harness.py", "evals/baseline.py", "evals/selection.py",
        "evals/memory_seed.py", "evals/scoring.py", "evals/metrics.py",
        "evals/generate_experiments.py", "evals/plans.py", "evals/simulate.py", "evals/looks.py",
        "evals/notes.py", "evals/edge_cases.py", "evals/seeds.json", "requirements.txt")


def current() -> dict[str, str]:
    """A hash for every frozen thing."""
    from evals.generate_experiments import TRUTH_PATH, content_hash

    files = sorted({p for pattern in CODE for p in ROOT.glob(pattern)})
    hashes = {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
    return hashes | {"database content": content_hash(config.DB_PATH),
                     "answer key": hashlib.sha256(TRUTH_PATH.read_bytes()).hexdigest()}


def differences() -> list[str]:
    if not FROZEN.exists():
        return ["nothing is frozen yet"]
    was, now = json.loads(FROZEN.read_text())["hashes"], current()
    return sorted(k for k in was.keys() | now.keys() if was.get(k) != now.get(k))


def frozen_id() -> str:
    return hashlib.sha256(FROZEN.read_bytes()).hexdigest()[:12]


def not_the_same(before: Path = BEFORE) -> list[str]:
    """Which of seeds, data and answer key differ from the reference record."""
    was, now = json.loads(before.read_text())["hashes"], current()
    return [k for k in SAME if was[k] != now[k]]


def final(same_data: bool = False) -> None:
    if FROZEN.exists():
        raise SystemExit("already frozen: delete evals/frozen.json only on purpose, and say so")
    if subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, capture_output=True,
                      text=True, check=True).stdout.strip():
        raise SystemExit("commit everything first, so the frozen code has a commit")
    seeds = json.loads(SEEDS.read_text())
    if same_data:
        changed = not_the_same()
        if changed:
            raise SystemExit(f"not the same experiments as the reference record: {changed}")
        about = {"same_data_as": hashlib.sha256(BEFORE.read_bytes()).hexdigest()[:12]}
    else:
        seeds |= {name: 100_000 + secrets.randbelow(900_000) for name in FINAL_SEEDS}
        SEEDS.write_text(json.dumps(seeds | {"kind": "final"}, indent=1) + "\n")
        # A new process, so that it reads the new seeds.
        subprocess.run([sys.executable, "-m", "evals.generate_experiments"], cwd=ROOT, check=True)
        about = {}
    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT,
                            capture_output=True, text=True, check=True).stdout.strip()
    FROZEN.write_text(json.dumps({
        "date": datetime.now(timezone.utc).isoformat(timespec="seconds"), "model": MODEL,
        "code_commit_before_seeds": commit, **about, "seeds": seeds, "hashes": current()},
        indent=1) + "\n")
    print(f"frozen as {frozen_id()}; commit evals/frozen.json")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--final", action="store_true")
    parser.add_argument("--same-data", action="store_true", help="with --final: keep seeds and data")
    args = parser.parse_args()
    if args.same_data and not args.final:
        parser.error("--same-data goes with --final")
    if args.final:
        final(args.same_data)
    else:
        print(differences() or f"matches the frozen state {frozen_id()}")


if __name__ == "__main__":
    main()
