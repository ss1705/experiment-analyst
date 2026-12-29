"""The events a test does not measure. If they differ between the groups too, missing or extra
records are a possible explanation; if the difference sits in one slice, a more likely one."""
from datetime import timedelta

import duckdb
import numpy as np

from src import config
from src.tools.common import InsufficientData, ToolError, analysis_tool
from src.tools.data import ARMS, USERS, load_counts, query_parts
from src.tools.effect import compare

# Events per user of one kind inside (or outside) a stretch of days. Inside, only users who had
# joined before the stretch ended can count.
WINDOW = USERS + """SELECT u.arm, COUNT(e.ts) FILTER (WHERE
    (e.ts >= CAST($first AS TIMESTAMP) AND e.ts < CAST($after AS TIMESTAMP)) = $inside) AS n
FROM users u LEFT JOIN events e ON e.exp_id = $exp AND e.user_id = u.user_id
     AND e.event_type = $kind AND e.ts >= u.joined AND e.ts < $stop
WHERE NOT $inside OR u.joined < CAST($after AS TIMESTAMP)
GROUP BY u.user_id, u.arm ORDER BY u.arm, u.user_id
"""
BY_DAY = USERS + """, days AS (
    SELECT CAST($start AS DATE) + CAST(i AS INTEGER) AS day, i + 1 AS number
    FROM range(0, date_diff('day', CAST($start AS DATE), CAST($stop AS DATE))) t(i))
SELECT d.number, u.arm, COUNT(DISTINCT u.user_id), COUNT(e.ts)
FROM days d JOIN users u ON u.joined < d.day + 1
LEFT JOIN events e ON e.exp_id = $exp AND e.user_id = u.user_id AND e.event_type = $kind
     AND e.ts >= u.joined AND e.ts >= d.day AND e.ts < d.day + 1
GROUP BY ALL ORDER BY d.number, u.arm
"""


def other_metric(primary: str) -> str:
    return next(name for name in config.METRICS if name != primary)


def _brief(control: np.ndarray, treatment: np.ndarray) -> dict:
    result = compare(control, treatment)
    return {k: result[k] for k in ("relative_lift", "difference", "p_value", "conclusion")}


def _setup(con: duckdb.DuckDBPyConnection, exp_id: str) -> tuple[str, dict, object]:
    """The unmeasured metric, query parameters for its events, and the start date."""
    primary, params = query_parts(con, exp_id, None)
    metric = other_metric(primary)
    start = con.execute("SELECT start_date FROM experiments WHERE exp_id = ?", [exp_id]).fetchone()[0]
    if start is None:
        raise InsufficientData("the experiment has no start date")
    return metric, params | {"kind": config.METRICS[metric]}, start


def _by_segment(con: duckdb.DuckDBPyConnection, exp_id: str, metric: str, by: str) -> dict:
    counts = load_counts(con, exp_id, metric, by)
    table = {}
    for segment in config.SEGMENTS[by]:
        try:
            table[segment] = _brief(*(counts.arm_values(arm, segment) for arm in ARMS))
        except InsufficientData as e:
            table[segment] = {"conclusion": "insufficient_data", "reason": e.reason}
    return table


def _by_day(con: duckdb.DuckDBPyConnection, params: dict, start) -> list[dict]:
    """New design against old, per calendar day, per user who had joined. Description only."""
    rates: dict[int, dict[str, float]] = {}
    for number, arm, users, events in con.execute(
            BY_DAY.format(dimension="platform"),
            {k: params[k] for k in ("exp", "kind", "stop")} | {"start": start}).fetchall():
        rates.setdefault(number, {})[arm] = (events, users)
    table = []
    for number, r in sorted(rates.items()):
        lift = None
        if r.get("control", (0, 0))[0] and "treatment" in r:
            (new, new_users), (old, old_users) = r["treatment"], r["control"]
            lift = round((new / new_users) / (old / old_users) - 1, 4)
        # The count shows how thin a day is (few users have joined on the first one).
        table.append({"day": number, "relative_lift": lift, "events": sum(n for n, _ in r.values())})
    return table


@analysis_tool("other_events_check")
def other_events_check(con: duckdb.DuckDBPyConnection, exp_id: str) -> tuple[list[str], dict]:
    metric, params, start = _setup(con, exp_id)
    counts = load_counts(con, exp_id, metric)
    overall = _brief(*(counts.arm_values(arm) for arm in ARMS))
    differs = overall["p_value"] < config.OTHER_ALPHA
    return (["other_events_differ"] if differs else []), {
        "metric": metric, "overall": overall, "threshold": config.OTHER_ALPHA,
        "by_platform": _by_segment(con, exp_id, metric, "platform"),
        "by_user_tenure": _by_segment(con, exp_id, metric, "user_tenure"),
        "by_day": _by_day(con, params, start)}


def _window(con: duckdb.DuckDBPyConnection, params: dict, first, after, inside: bool) -> dict:
    values = {k: params[k] for k in ("exp", "kind", "stop")}
    rows = con.execute(WINDOW.format(dimension="platform"),
                       values | {"first": first, "after": after, "inside": inside}).fetchall()
    return _brief(*(np.array([n for a, n in rows if a == arm], dtype=float) for arm in ARMS))


def _days_slice(con, params: dict, start, from_day: str, to_day: str) -> tuple[str, dict, dict, float]:
    first, last = int(from_day), int(to_day)
    if not 0 <= last - first < config.MAX_SLICE_DAYS:
        raise ToolError("invalid_argument")
    begin, after = start + timedelta(days=first - 1), start + timedelta(days=last)
    return (f"days {first} to {last}", _window(con, params, begin, after, True),
            _window(con, params, begin, after, False), (last - first + 1) / config.DURATION_LIMIT_DAYS)


def _segment_slice(con, exp_id: str, metric: str, by: str, value: str) -> tuple[str, dict, dict, float]:
    counts = load_counts(con, exp_id, metric, by)
    chosen = counts.segment == value
    inside, outside = (_brief(*(counts.n[part & (counts.arm == arm)] for arm in ARMS))
                       for part in (chosen, ~chosen))
    return f"{by.replace('_', ' ')} {value}", inside, outside, float(chosen.mean())


@analysis_tool("slice_check")
def slice_check(con: duckdb.DuckDBPyConnection, exp_id: str, platform: str = "", user_tenure: str = "",
                from_day: str = "", to_day: str = "") -> tuple[list[str], dict]:
    """Exactly one slice: a platform, a user tenure, or a run of days."""
    if sum(map(bool, (platform, user_tenure, from_day or to_day))) != 1 or bool(from_day) != bool(to_day):
        raise ToolError("invalid_argument")
    metric, params, start = _setup(con, exp_id)
    counts = load_counts(con, exp_id, metric)
    overall = _brief(*(counts.arm_values(arm) for arm in ARMS))
    if from_day:
        words, inside, outside, share = _days_slice(con, params, start, from_day, to_day)
    else:
        by, value = ("platform", platform) if platform else ("user_tenure", user_tenure)
        if value not in config.SEGMENTS[by]:
            raise ToolError("invalid_argument")
        words, inside, outside, share = _segment_slice(con, exp_id, metric, by, value)
    # Located: a difference overall, clear inside the slice, and neither clear nor large elsewhere.
    located = (share <= config.MAX_SLICE_SHARE  # most of the users is not "one place"
               and overall["p_value"] < config.OTHER_ALPHA and inside["p_value"] < config.OTHER_ALPHA
               and outside["p_value"] >= config.ALPHA and None not in (inside["relative_lift"], outside["relative_lift"])
               and abs(outside["relative_lift"]) <= config.ELSEWHERE_SHARE * abs(inside["relative_lift"]))
    return (["difference_located"] if located else []), {
        "metric": metric, "slice": words, "share_of_slice": round(share, 3), "inside": inside, "elsewhere": outside,
        "overall_p_value": overall["p_value"], "located": located}
