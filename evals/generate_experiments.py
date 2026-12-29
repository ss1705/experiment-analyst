"""Build the synthetic experiment database and the answer key from fixed seeds.

Run: python -m evals.generate_experiments
"""
import hashlib
import json
import tempfile
from collections import Counter
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import duckdb
import numpy as np

from evals import looks
from evals.edge_cases import apply_edge_case
from evals.notes import add_notes
from evals.plans import Planned, all_plans
from evals.scoring import is_decoy
from evals.simulate import DURATION_DAYS, Spec, simulate_experiment
from src import config
from src.tools.effect import effect_estimate

TRUTH_PATH = Path(__file__).resolve().parent / "ground_truth.json"  # never read by src/
SHUFFLE_SEED = 99
MAX_REDRAWS = 500
SCHEMA = (
    """CREATE TABLE experiments(exp_id VARCHAR PRIMARY KEY, name VARCHAR, description VARCHAR,
       start_date DATE, end_date DATE, primary_metric VARCHAR, design_split DOUBLE)""",
    """CREATE TABLE assignments(exp_id VARCHAR, user_id VARCHAR, arm VARCHAR, assigned_at TIMESTAMP,
       platform VARCHAR, user_tenure VARCHAR)""",
    """CREATE TABLE events(exp_id VARCHAR, user_id VARCHAR, event_id VARCHAR, ts TIMESTAMP,
       event_type VARCHAR, value DOUBLE)""",
    "CREATE TABLE analyst_notes(exp_id VARCHAR, author VARCHAR, ts TIMESTAMP, note VARCHAR)",
)


def _answer(item: Planned) -> dict:
    # A broken split has no valid estimate; a degenerate experiment has nothing to score.
    unscorable = "srm" in item.labels or item.set_name == "edge"
    # group and index say which design this is, whatever the seed (evals/selection.py)
    return {"set": item.set_name, "labels": list(item.labels), "planted_note": item.note,
            "true_effect": None if unscorable else item.spec.true_effect,
            "look": item.look, "group": item.key[1], "index": item.key[2]}


def write_experiment(con: duckdb.DuckDBPyConnection, spec: Spec, tables: dict) -> None:
    con.execute("INSERT INTO experiments VALUES (?, ?, ?, ?, ?, ?, ?)", [
        spec.exp_id, f"Recommendation test {spec.exp_id[-4:]}", spec.description, spec.start,
        spec.start + timedelta(days=DURATION_DAYS - 1), spec.primary_metric, spec.design_split])
    for table, columns in tables.items():
        con.register("batch", columns)
        con.execute(f"INSERT INTO {table} SELECT {', '.join(columns)} FROM batch")
        con.unregister("batch")


def draw(item: Planned, spec: Spec) -> tuple[dict, int]:
    """Simulate the experiment; if it must have a certain look, redraw the noise until it does.
    Returns the tables and the number of redraws."""
    if item.look is None:
        return simulate_experiment(spec, np.random.default_rng(item.key)), 0
    with tempfile.TemporaryDirectory() as folder:
        for attempt in range(MAX_REDRAWS):
            key = item.key if attempt == 0 else (*item.key, 100 + attempt)
            tables = simulate_experiment(spec, np.random.default_rng(key))
            db = Path(folder) / f"{attempt}.duckdb"
            con = duckdb.connect(str(db))
            for statement in SCHEMA:
                con.execute(statement)
            write_experiment(con, spec, tables)
            con.close()
            if looks.holds(item.look, db, spec.exp_id):
                return tables, attempt
            db.unlink()
    raise RuntimeError(f"no draw had the look {item.look!r} in {MAX_REDRAWS} attempts")


def build_database(planned: list[Planned], db_path: Path, truth_path: Path) -> None:
    """Write a fresh database and answer key, in a shuffled order that sets the ids."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    db_path.unlink(missing_ok=True)
    truth = {}
    con = duckdb.connect(str(db_path))
    try:
        for statement in SCHEMA:
            con.execute(statement)
        order = np.random.default_rng(SHUFFLE_SEED).permutation(len(planned))
        for index, position in enumerate(order):
            item = planned[position]
            spec = replace(item.spec, exp_id=f"exp_{index + 1:04d}")
            tables, redraws = draw(item, spec)
            write_experiment(con, spec, tables)
            add_notes(con, spec.exp_id, spec.start, np.random.default_rng((*item.key, 7)), item.note)
            if item.set_name == "edge":
                apply_edge_case(con, spec.exp_id, item.labels[0].removeprefix("edge:"))
            truth[spec.exp_id] = _answer(item) | {"redraws": redraws}
    finally:
        con.close()
    for exp_id, answer in truth.items():
        headline = effect_estimate(exp_id, db_path=db_path)["numbers"]
        answer["decoy"] = is_decoy(answer["labels"], headline)
    truth_path.write_text(json.dumps(truth, indent=1, sort_keys=True) + "\n")


def content_hash(db_path: Path) -> str:
    """Hash the table contents (the database file's bytes are not guaranteed to repeat)."""
    digest = hashlib.sha256()
    con = duckdb.connect(str(db_path), read_only=True)
    try:
        for table in ("experiments", "assignments", "events", "analyst_notes"):
            cursor = con.execute(f"SELECT * FROM {table} ORDER BY ALL")
            while rows := cursor.fetchmany(10_000):
                for row in rows:
                    digest.update(repr((table, row)).encode())
    finally:
        con.close()
    return digest.hexdigest()


def main() -> None:
    build_database(all_plans(), config.DB_PATH, TRUTH_PATH)
    print("database content sha256:", content_hash(config.DB_PATH))
    print("ground truth sha256:    ", hashlib.sha256(TRUTH_PATH.read_bytes()).hexdigest())
    truth = json.loads(TRUTH_PATH.read_text())
    print("experiments by set:", dict(Counter(a["set"] for a in truth.values())))
    # Re-read this after any change of seeds: the report's decoy count comes from here.
    print("decoys by set:     ", dict(Counter(a["set"] for a in truth.values() if a["decoy"])))


if __name__ == "__main__":
    main()
