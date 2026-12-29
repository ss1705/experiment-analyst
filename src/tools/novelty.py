"""Is the treatment's lead shrinking as users get used to it?"""
import duckdb
import numpy as np

from src import config
from src.tools.common import InsufficientData, analysis_tool
from src.tools.data import ARMS, load_exposure
from src.tools.effect import compare, rounded

EDGE_DAYS = 3  # "early" = first three exposure days, "late" = last three of the window


def _window(control: np.ndarray, treatment: np.ndarray) -> dict:
    """Compare one part of the window. A silent stretch is reported, not fatal: a lead
    that vanishes into no activity at all is still a fading lead."""
    try:
        result = compare(control, treatment)
    except InsufficientData:
        return {"difference": rounded(treatment.mean() - control.mean()),
                "conclusion": "insufficient_data"}
    return {k: result[k] for k in ("difference", "ci_low", "ci_high", "conclusion")}


@analysis_tool("novelty_check")
def novelty_check(con: duckdb.DuckDBPyConnection, exp_id: str, metric: str | None = None,
                  data: str = "raw") -> tuple[list[str], dict]:
    exposure = load_exposure(con, exp_id, metric, data)
    window = config.NOVELTY_WINDOW_DAYS
    # The trend uses only users seen for the whole window, so every day has the same people.
    complete = exposure.full_days >= window
    values = [exposure.daily[complete & (exposure.arm == arm), :window] for arm in ARMS]
    if min(len(v) for v in values) < config.MIN_USERS_PER_ARM:
        raise InsufficientData(f"too few users in each arm were observed for {window} full days")

    # Each user's own slope (events per day, per day). Users are independent, days are not,
    # so the arms are compared on these per-user slopes.
    day = np.arange(window) - (window - 1) / 2
    trend = compare(*(v @ day / (day @ day) for v in values))
    early = _window(*(v[:, :EDGE_DAYS].mean(axis=1) for v in values))
    late = _window(*(v[:, -EDGE_DAYS:].mean(axis=1) for v in values))
    detected = (trend["difference"] < 0 and trend["p_value"] < config.ALPHA
                and early["difference"] > 0)

    per_day = []
    for d in range(exposure.daily.shape[1]):
        seen = [exposure.daily[(exposure.full_days > d) & (exposure.arm == arm), d] for arm in ARMS]
        if min(s.size for s in seen) < config.MIN_USERS_PER_ARM:
            break
        per_day.append({"exposure_day": d + 1, "users": sum(s.size for s in seen),
                        "difference": round(float(seen[1].mean() - seen[0].mean()), 5)})

    flags = ["novelty_detected"] if detected else []
    if exposure.events_ignored:
        flags.append("events_ignored")
    cleaning = {} if data == "raw" else {
        "corrections": {"data": data}, "hours_excluded": exposure.hours_excluded,
        "events_removed": exposure.events_removed}
    return flags, cleaning | {
        "metric": exposure.metric, "unit": "events per user per day",
        "events_ignored": exposure.events_ignored,
        "window_days": window, "users_in_trend": int(sum(len(v) for v in values)),
        "trend_slope_per_day": trend["difference"], "trend_p_value": trend["p_value"],
        "early_days": early,
        "late_days": late,
        "daily_difference": per_day,
        "novelty_detected": detected,
    }
