"""Load per-user event counts, either as totals or by day since each user joined."""
from dataclasses import dataclass

import duckdb
import numpy as np

from src import config
from src.tools.common import InsufficientData, ToolError

ARMS = ("control", "treatment")
MAX_EXPOSURE_DAYS = 120  # longer than any plausible test; guards against absurd join dates
# Corrections that can be stacked on the same data.
CORRECTIONS = {"data": ("raw", "cleaned"), "days": ("all", "later")}

# Grouping assignments first means a repeated row cannot count a user's events twice.
# {dimension} is only ever a key of config.SEGMENTS, checked before formatting.
USERS = """
WITH users AS (SELECT user_id, arm, MIN(assigned_at) AS joined, MIN({dimension}) AS segment
               FROM assignments WHERE exp_id = $exp AND arm IN ('control', 'treatment')
               GROUP BY user_id, arm)
"""
# Only events after the user joined and inside the experiment dates count.
JOIN_EVENTS = """
FROM users u
LEFT JOIN events e ON e.exp_id = $exp AND e.user_id = u.user_id AND e.event_type = $kind
     AND e.ts >= u.joined AND e.ts < $stop
"""
# One row per user per arm, with 0 for users who did nothing. Counts events from exposure day
# $from_day + 1 onwards; with $later, only complete days. "clean" counts each event id once and
# skips the hours in $hours. Both counts come back, so removals can be reported.
SKIPPED = "list_contains(CAST($hours AS TIMESTAMP[]), date_trunc('hour', e.ts))"
PER_USER = USERS + """, observed AS (
    SELECT *, CAST(FLOOR((epoch(CAST($stop AS TIMESTAMP)) - epoch(joined)) / 86400) AS INTEGER) AS full_days
    FROM users)
SELECT u.arm, u.segment, u.full_days, COUNT(e.ts) AS raw,
       COUNT(DISTINCT e.event_id) FILTER (WHERE NOT """ + SKIPPED + """)
       + COUNT(e.ts) FILTER (WHERE e.event_id IS NULL AND NOT """ + SKIPPED + """) AS clean
FROM observed u
LEFT JOIN events e ON e.exp_id = $exp AND e.user_id = u.user_id AND e.event_type = $kind
     AND e.ts >= u.joined + to_days(CAST($from_day AS INTEGER))
     AND e.ts < CASE WHEN $later THEN u.joined + to_days(u.full_days) ELSE CAST($stop AS TIMESTAMP) END
WHERE u.full_days > $from_day OR NOT $later
GROUP BY u.user_id, u.arm, u.segment, u.full_days ORDER BY u.arm, u.user_id
"""
# Day 0 is the first 24 hours after the user joined. full_days = complete days observed.
# "raw" and "clean" mean the same as in PER_USER.
PER_USER_DAILY = USERS + """
SELECT u.arm, u.user_id,
       CAST(FLOOR((epoch(CAST($stop AS TIMESTAMP)) - epoch(u.joined)) / 86400) AS BIGINT) AS full_days,
       CAST(FLOOR((epoch(e.ts) - epoch(u.joined)) / 86400) AS BIGINT) AS day,
       COUNT(e.ts) AS raw,
       COUNT(DISTINCT e.event_id) FILTER (WHERE NOT """ + SKIPPED + """)
       + COUNT(e.ts) FILTER (WHERE e.event_id IS NULL AND NOT """ + SKIPPED + """) AS clean""" + JOIN_EVENTS + """
GROUP BY ALL ORDER BY u.arm, u.user_id, day
"""
# Every event type: a logging outage is not specific to one metric.
HOURLY = USERS + """SELECT date_trunc('hour', e.ts) AS hour, u.arm, COUNT(*) AS n
FROM users u JOIN events e ON e.exp_id = $exp AND e.user_id = u.user_id
     AND e.ts >= u.joined AND e.ts < $stop
GROUP BY ALL ORDER BY hour, u.arm
"""
IGNORED_EVENTS = USERS + """
SELECT COUNT(*) FROM events e WHERE e.exp_id = $exp AND e.event_type = $kind AND NOT EXISTS (
    SELECT 1 FROM users u WHERE u.user_id = e.user_id AND e.ts >= u.joined AND e.ts < $stop)
"""


@dataclass(frozen=True)
class Counts:
    """One entry per user: arm, segment and events (per day when only later days are used)."""
    metric: str
    arm: np.ndarray
    segment: np.ndarray  # allowlisted names, or "other"
    n: np.ndarray
    events_ignored: int
    hours_excluded: int = 0
    events_removed: int = 0  # by cleaning
    unit: str = "events per user"

    def arm_values(self, arm: str, segment: str | None = None) -> np.ndarray:
        chosen = self.arm == arm
        if segment is not None:
            chosen &= self.segment == segment
        return self.n[chosen]


@dataclass(frozen=True)
class Exposure:
    """One row per user: arm, complete days observed, and events on each exposure day."""
    metric: str
    arm: np.ndarray
    full_days: np.ndarray
    daily: np.ndarray  # users x days
    events_ignored: int
    hours_excluded: int = 0
    events_removed: int = 0  # by cleaning


def query_parts(con: duckdb.DuckDBPyConnection, exp_id: str,
                 metric: str | None) -> tuple[str, dict]:
    """Validate the experiment and metric; return the metric and the query parameters."""
    primary, end = con.execute(
        "SELECT primary_metric, end_date FROM experiments WHERE exp_id = ?", [exp_id]).fetchone()
    if metric is None:
        if primary not in config.METRICS:
            raise InsufficientData("the primary metric is missing or not one this analyst knows")
        metric = primary
    elif not isinstance(metric, str) or metric not in config.METRICS:
        raise ToolError("invalid_argument")
    if end is None:
        raise InsufficientData("the experiment has no end date")
    stop = con.execute("SELECT CAST(? AS DATE) + 1", [end]).fetchone()[0]
    if con.execute("""SELECT 1 FROM assignments WHERE exp_id = ?
                      AND (assigned_at IS NULL OR assigned_at >= ?) LIMIT 1""", [exp_id, stop]).fetchone():
        raise InsufficientData("some users have no assignment time, or were assigned after the "
                               "experiment ended")
    return metric, {"exp": exp_id, "kind": config.METRICS[metric], "stop": stop}


def find_gaps(con: duckdb.DuckDBPyConnection, params: dict) -> dict[str, list]:
    """Hours in which one arm logged nothing although chance cannot explain the silence.

    Over a run of consecutive silent hours holding N events (all from the other arm), the
    chance of that by luck is (1 - arm's share of users) ** N.
    """
    shared = {k: params[k] for k in ("exp", "stop")}
    users = dict(con.execute(USERS.format(dimension="platform")
                             + "SELECT arm, COUNT(*) FROM users GROUP BY arm",
                             {"exp": params["exp"]}).fetchall())
    hours: dict = {}
    for hour, arm, n in con.execute(HOURLY.format(dimension="platform"), shared).fetchall():
        hours.setdefault(hour, {})[arm] = n
    gaps = {arm: [] for arm in ARMS}
    for arm in ARMS:
        share = users.get(arm, 0) / max(sum(users.values()), 1)
        run, events = [], 0
        for hour, by_arm in [*sorted(hours.items()), (None, {arm: 1})]:  # sentinel ends a run
            if not by_arm.get(arm):
                run.append(hour)
                events += sum(by_arm.values())
                continue
            if run and (1 - share) ** events < config.GAP_CHANCE:
                gaps[arm] += run
            run, events = [], 0
    return gaps


def load_counts(con: duckdb.DuckDBPyConnection, exp_id: str, metric: str | None,
                dimension: str = "platform", data: str = "raw", days: str = "all") -> Counts:
    """Fetch per-user event counts. `metric` None means the experiment's primary metric.

    data="cleaned": each event once, without the hours one arm failed to log.
    days="later": events per day after the settling-in period, for users seen that long.
    """
    if (not isinstance(dimension, str) or dimension not in config.SEGMENTS
            or data not in CORRECTIONS["data"] or days not in CORRECTIONS["days"]):
        raise ToolError("invalid_argument")
    metric, params = query_parts(con, exp_id, metric)
    ignored = con.execute(IGNORED_EVENTS.format(dimension=dimension), params).fetchone()[0]
    hours = []
    if data == "cleaned":
        hours = _gap_hours(con, params)
    later = days == "later"
    start = config.STEADY_STATE_FROM_DAY if later else 0
    rows = con.execute(PER_USER.format(dimension=dimension),
                       params | {"hours": hours, "from_day": start, "later": later}).fetchall()
    full_days = np.array([r[2] for r in rows], dtype=float)
    if later and full_days.size and full_days.max() > MAX_EXPOSURE_DAYS:
        raise InsufficientData("some users appear to have been exposed for implausibly long")
    n = np.array([r[4] if data == "cleaned" else r[3] for r in rows], dtype=float)
    removed = int(sum(r[3] - r[4] for r in rows)) if data == "cleaned" else 0
    if later:
        n = n / (full_days - start)
    known = config.SEGMENTS[dimension]
    return Counts(
        metric=metric,
        arm=np.array([r[0] for r in rows], dtype=object),
        # Segment names are data: anything unexpected is renamed and never passed on.
        segment=np.array([r[1] if r[1] in known else "other" for r in rows], dtype=object),
        n=n, events_ignored=ignored, hours_excluded=len(hours), events_removed=removed,
        unit="events per user per day" if later else "events per user")


def _gap_hours(con: duckdb.DuckDBPyConnection, params: dict) -> list:
    """Every hour in which either arm failed to log. Cleaning leaves these out for both."""
    return sorted({h for missing in find_gaps(con, params).values() for h in missing})


def load_exposure(con: duckdb.DuckDBPyConnection, exp_id: str, metric: str | None,
                  data: str = "raw") -> Exposure:
    if data not in CORRECTIONS["data"]:
        raise ToolError("invalid_argument")
    metric, params = query_parts(con, exp_id, metric)
    hours = _gap_hours(con, params) if data == "cleaned" else []
    rows = con.execute(PER_USER_DAILY.format(dimension="platform"), params | {"hours": hours}).fetchall()
    ignored = con.execute(IGNORED_EVENTS.format(dimension="platform"), params).fetchone()[0]
    users: dict[tuple[str, str], int] = {}
    for arm, user_id, *_ in rows:
        users.setdefault((arm, user_id), len(users))
    horizon = max((r[2] for r in rows), default=0)
    if horizon > MAX_EXPOSURE_DAYS:
        raise InsufficientData("some users appear to have been exposed for implausibly long")
    arms = np.empty(len(users), dtype=object)
    full_days = np.zeros(len(users), dtype=int)
    daily = np.zeros((len(users), max(horizon, 0) + 1))
    removed = 0
    for arm, user_id, days, day, raw, clean in rows:
        i = users[arm, user_id]
        arms[i], full_days[i] = arm, max(days, 0)
        if day is not None:
            daily[i, day] = clean if data == "cleaned" else raw
            removed += raw - clean if data == "cleaned" else 0
    return Exposure(metric, arms, full_days, daily[:, :max(horizon, 0)], ignored, len(hours),
                    int(removed))
