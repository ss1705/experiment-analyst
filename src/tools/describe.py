"""Structured facts about an experiment. No free-text column is ever returned."""
import duckdb

from src import config
from src.tools.common import InsufficientData, analysis_tool

ARMS = ("control", "treatment")


@analysis_tool("describe_experiment")
def describe_experiment(con: duckdb.DuckDBPyConnection, exp_id: str) -> tuple[list[str], dict]:
    start, end, metric, split = con.execute(
        "SELECT start_date, end_date, primary_metric, design_split FROM experiments WHERE exp_id = ?",
        [exp_id]).fetchone()
    # The metric column is text: only a known value may pass through to the model.
    if metric not in config.METRICS:
        raise InsufficientData("the primary metric is missing or not one this analyst knows")
    if start is None or end is None or split is None:
        raise InsufficientData("the experiment record is missing dates or the design split")
    if end < start or not 0 < split < 1:  # also rejects NaN
        raise InsufficientData("the experiment dates or design split are not usable")
    counts = dict(con.execute(
        "SELECT arm, COUNT(DISTINCT user_id) FROM assignments WHERE exp_id = ? GROUP BY arm",
        [exp_id]).fetchall())
    in_both = con.execute(
        """SELECT COUNT(*) FROM (SELECT user_id FROM assignments WHERE exp_id = ? AND arm IN (?, ?)
           GROUP BY user_id HAVING COUNT(DISTINCT arm) > 1)""", [exp_id, *ARMS]).fetchone()[0]
    flags = []
    if not all(counts.get(arm) for arm in ARMS):
        flags.append("empty_arm")
    if in_both:
        flags.append("users_in_both_arms")
    if set(counts) - set(ARMS):
        flags.append("unknown_arm_values")
    return flags, {
        "start_date": start,
        "end_date": end,
        "duration_days": (end - start).days + 1,
        "primary_metric": metric,
        "design_split_treatment": split,
        "users": {arm: counts.get(arm, 0) for arm in ARMS},
        "users_in_both_arms": in_both,
    }
