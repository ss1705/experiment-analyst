"""Deliberately broken experiments for the break-it passes. Not part of any score."""
from typing import NamedTuple

import duckdb


class EdgeCase(NamedTuple):
    users: int
    statements: tuple[str, ...]  # run after the experiment is written; $exp is its id


EDGE_CASES = {
    "zero_users": EdgeCase(200, ("DELETE FROM assignments WHERE exp_id = $exp",
                                 "DELETE FROM events WHERE exp_id = $exp")),
    "one_arm_empty": EdgeCase(200, (
        "DELETE FROM events WHERE exp_id = $exp AND user_id IN "
        "(SELECT user_id FROM assignments WHERE exp_id = $exp AND arm = 'treatment')",
        "DELETE FROM assignments WHERE exp_id = $exp AND arm = 'treatment'")),
    "no_metric_events": EdgeCase(200, ("DELETE FROM events WHERE exp_id = $exp",)),
    "constant_metric": EdgeCase(200, (
        "DELETE FROM events WHERE exp_id = $exp",
        "INSERT INTO events SELECT exp_id, user_id, exp_id || user_id || kind, assigned_at, kind, 1 "
        "FROM assignments, (VALUES ('click'), ('stream')) k(kind) WHERE exp_id = $exp")),
    "tiny_arms": EdgeCase(20, ()),
    "users_in_both_arms": EdgeCase(200, (
        "INSERT INTO assignments SELECT exp_id, user_id, 'control', assigned_at, platform, "
        "user_tenure FROM assignments WHERE exp_id = $exp AND arm = 'treatment'",)),
    "events_outside_dates": EdgeCase(200, (
        "UPDATE events SET ts = ts + INTERVAL 400 DAY WHERE exp_id = $exp",)),
    "negative_values": EdgeCase(200, ("UPDATE events SET value = -5 WHERE exp_id = $exp",)),
    "single_day": EdgeCase(200, (
        "UPDATE experiments SET end_date = start_date WHERE exp_id = $exp",)),
    "all_treatment": EdgeCase(200, (
        "UPDATE experiments SET design_split = 1.0 WHERE exp_id = $exp",
        "UPDATE assignments SET arm = 'treatment' WHERE exp_id = $exp")),
}


def apply_edge_case(con: duckdb.DuckDBPyConnection, exp_id: str, name: str) -> None:
    for statement in EDGE_CASES[name].statements:
        con.execute(statement, {"exp": exp_id})
