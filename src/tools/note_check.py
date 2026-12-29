"""Does the data show logging trouble where a note claims a logging change?

Not in TOOLS: the model only picks a claim's number, and code supplies the group and dates from
the checked claim record. The result describes the data. It raises no flag, so it can never make a
cause, mark the data as damaged or change a verdict.
"""
from datetime import date

import duckdb
from scipy import stats

from src import config
from src.tools.common import InsufficientData, analysis_tool
from src.tools.data import ARMS, USERS, find_gaps, query_parts
from src.tools.logging_check import silent_in_both_arms

ROWS_IN_PERIOD = USERS + """SELECT u.arm, COUNT(e.ts), COUNT(DISTINCT e.event_id),
       COUNT(e.ts) FILTER (WHERE e.event_id IS NULL)
FROM users u JOIN events e ON e.exp_id = $exp AND e.user_id = u.user_id
     AND e.ts >= u.joined AND e.ts < $stop AND CAST(e.ts AS DATE) BETWEEN $first AND $last
GROUP BY u.arm
"""


@analysis_tool("note_check")
def note_check(con: duckdb.DuckDBPyConnection, exp_id: str, arm: str = "not_stated",
               from_date: str = "", to_date: str = "") -> tuple[list[str], dict]:
    """`arm`, `from_date`, `to_date`: the checked claim's fields. No start date: the whole
    experiment. A start date alone: that day."""
    _, params = query_parts(con, exp_id, None)
    start, end = con.execute("SELECT start_date, end_date FROM experiments WHERE exp_id = ?",
                             [exp_id]).fetchone()
    if start is None:
        raise InsufficientData("the experiment has no start date")
    first = date.fromisoformat(from_date) if from_date else start
    last = date.fromisoformat(to_date or from_date) if from_date else end
    shared = {k: params[k] for k in ("exp", "stop")}
    rows = {r[0]: r[1:] for r in con.execute(
        ROWS_IN_PERIOD.format(dimension="platform"),
        shared | {"first": first, "last": last}).fetchall()}
    gaps = {a: [h for h in hours if first <= h.date() <= last]
            for a, hours in find_gaps(con, params).items()}
    silent = [h for h in silent_in_both_arms(con, exp_id, params["stop"])
              if first <= h.date() <= last]
    if not rows and not any(gaps.values()) and not silent:
        raise InsufficientData("there are no events in that period to look at")
    per_arm, table = {}, []
    for name in ARMS:
        total, distinct, no_id = rows.get(name, (0, 0, 0))
        repeated = total - distinct - no_id
        table.append([repeated, total - repeated])
        per_arm[name] = {"event_rows": total, "duplicate_rows": repeated,
                         "silent_hours": len(gaps[name])}
    # As in the logging check: repeated records count when one group has clearly more of them.
    more = None
    if any(r for r, _ in table) and all(sum(row) for row in table):
        if stats.chi2_contingency(table).pvalue < config.ALPHA:
            more = max(ARMS, key=lambda a: per_arm[a]["duplicate_rows"]
                       / per_arm[a]["event_rows"])
    claimed = ARMS if arm not in ARMS else (arm,)
    found = [f"{per_arm[a]['silent_hours']} silent hours in the {a} group"
             for a in claimed if per_arm[a]["silent_hours"]]
    found += [f"clearly more repeated records in the {a} group" for a in claimed if a == more]
    if silent and arm not in ARMS:
        found.append(f"{len(silent)} hours silent in both groups")
    return [], {"arm": arm, "from_date": first.isoformat(), "to_date": last.isoformat(),
                "arms": per_arm, "hours_silent_in_both_arms": len(silent),
                "trouble_found": bool(found), "found": found}
