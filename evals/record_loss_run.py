"""Run every experiment of one database through the whole graph with the free stand-in model and
save one line per run.
  python -m evals.record_loss_run <database> <answer key> <output> [--without-check]
--without-check keeps the unmeasured-event check from raising its flag, to show what it changes."""
import json
import sys
from pathlib import Path

from evals import harness, selection
from evals.standin import StandIn
from src import config
from src.tools import TOOLS


def _silence(name: str) -> None:
    """The check still runs, but raises no flag, in this process only."""
    tool = TOOLS[name]
    TOOLS[name] = tool._replace(run=lambda *a, **k: tool.run(*a, **k) | {"flags": []})


def main() -> None:
    database, truth_path, out = map(Path, sys.argv[1:4])
    config.DB_PATH = database.resolve()
    truth = json.loads(truth_path.read_text())
    if "--without-check" in sys.argv:
        _silence("other_events_check")
    rows = {}
    for exp_id in sorted(truth):
        record = harness.execute(selection.Run("main", exp_id, 1, "off"), StandIn(), truth, True)
        verdict = record["verdict"]
        rows[exp_id] = {
            "status": record["status"], "trust": verdict["trust"], "labels": verdict["labels"],
            "cannot_tell_reason": verdict["cannot_tell_reason"], "checks": record["budget"]["checks"],
            "headline": record["evidence"][0]["result"]["numbers"].get("conclusion"),
            "other_differs": any("other_events_differ" in e["result"]["flags"] for e in record["evidence"]),
            "slices": [{"slice": e["result"]["numbers"].get("slice"),
                        "located": e["result"]["numbers"].get("located")}
                       for e in record["evidence"] if e["tool"] == "slice_check"]}
    out.write_text(json.dumps(rows, indent=1) + "\n")


if __name__ == "__main__":
    main()
