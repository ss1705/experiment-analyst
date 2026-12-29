"""Can the event log be trusted? Duplicates, silent hours and unknown event types."""
from datetime import datetime, timedelta

import duckdb
import numpy as np
from scipy import stats

from src import config
from src.tools.common import InsufficientData, analysis_tool
from src.tools.data import ARMS, USERS, find_gaps, query_parts

LOG_TOTALS = USERS + """SELECT u.arm, COUNT(DISTINCT u.user_id), COUNT(e.ts),
       COUNT(DISTINCT e.event_id), COUNT(e.ts) FILTER (WHERE e.event_id IS NULL)
FROM users u LEFT JOIN events e ON e.exp_id = $exp AND e.user_id = u.user_id
     AND e.ts >= u.joined AND e.ts < $stop
GROUP BY u.arm
"""


def silent_in_both_arms(con: duckdb.DuckDBPyConnection, exp_id: str, stop) -> list[datetime]:
    """Stretches with no events from anyone that normal traffic cannot explain."""
    start = con.execute("SELECT start_date FROM experiments WHERE exp_id = ?", [exp_id]).fetchone()[0]
    if start is None:
        raise InsufficientData("the experiment has no start date")
    first = datetime.combine(start, datetime.min.time()) + timedelta(hours=config.QUIET_START_HOURS)
    last = datetime.combine(stop, datetime.min.time())
    counts = dict(con.execute(
        """SELECT date_trunc('hour', ts), COUNT(*) FROM events
           WHERE exp_id = ? AND ts >= ? AND ts < ? GROUP BY 1""", [exp_id, first, last]).fetchall())
    if not counts:
        return []
    usual = float(np.percentile(list(counts.values()), 25))  # a deliberately low traffic rate
    silent, run = [], []
    hours = int((last - first).total_seconds() // 3600)
    for i in range(hours + 1):  # the extra step closes a run that reaches the end
        hour = first + timedelta(hours=i)
        if i < hours and hour not in counts:
            run.append(hour)
            continue
        if run and np.exp(-usual * len(run)) < config.GAP_CHANCE:
            silent += run
        run = []
    return silent


@analysis_tool("logging_check")
def logging_check(con: duckdb.DuckDBPyConnection, exp_id: str) -> tuple[list[str], dict]:
    _, params = query_parts(con, exp_id, None)
    shared = {k: params[k] for k in ("exp", "stop")}
    totals = {row[0]: row[1:] for row in
              con.execute(LOG_TOTALS.format(dimension="platform"), shared).fetchall()}
    if any(totals.get(arm, (0,))[0] < config.MIN_USERS_PER_ARM for arm in ARMS):
        raise InsufficientData("too few users in at least one arm")
    if not sum(totals[arm][1] for arm in ARMS):
        raise InsufficientData("there are no events to check")

    per_arm, table = {}, []
    gaps = find_gaps(con, params)
    for arm in ARMS:
        users, rows, distinct, no_id = totals[arm]
        duplicates = rows - distinct - no_id
        table.append([duplicates, rows - duplicates])
        per_arm[arm] = {
            "users": users, "event_rows": rows, "events_per_user": round(rows / users, 4),
            "duplicate_rows": duplicates,
            "duplicate_share": round(duplicates / rows, 5) if rows else 0.0,
            "rows_without_id": no_id,
            "missing_hours": len(gaps[arm]),
            "first_missing_hour": gaps[arm][0] if gaps[arm] else None,
            "last_missing_hour": gaps[arm][-1] if gaps[arm] else None,
        }
    any_duplicates = any(row[0] for row in table)
    p_value = None
    if any_duplicates and all(sum(row) for row in table):
        p_value = float(f"{stats.chi2_contingency(table).pvalue:.4g}")
    # Duplicates matter for the comparison when one arm has clearly more of them.
    uneven = p_value is not None and p_value < config.ALPHA
    missing = any(gaps.values())
    silent = silent_in_both_arms(con, exp_id, params["stop"])
    unknown = con.execute(
        """SELECT COUNT(*) FROM events WHERE exp_id = ?
           AND (event_type IS NULL OR NOT list_contains(?, event_type))""",
        [exp_id, list(config.METRICS.values())]).fetchone()[0]
    flags = [name for name, on in (
        ("duplicates_present", any_duplicates),
        ("duplicate_events", uneven),
        ("missing_hours", missing),
        ("rows_without_id", any(per_arm[a]["rows_without_id"] for a in ARMS)),
        ("silent_hours", silent),
        ("unknown_event_types", unknown),
        ("logging_anomaly", uneven or missing)) if on]
    return flags, {"arms": per_arm, "duplicate_rate_p_value": p_value,
                   "hours_silent_in_both_arms": len(silent), "rows_of_unknown_event_type": unknown,
                   "logging_anomaly": uneven or missing}
