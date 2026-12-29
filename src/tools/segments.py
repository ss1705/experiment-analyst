"""Does the overall result hold within each kind of user, and do the arms differ in mix?"""
import duckdb
import numpy as np
from scipy import stats

from src import config
from src.tools.common import InsufficientData, analysis_tool
from src.tools.data import ARMS, Counts, load_counts
from src.tools.effect import compare, stratified

KEEP = ("difference", "ci_low", "ci_high", "relative_lift", "conclusion")


def _mix_p_value(counts: Counts, segments: list[str]) -> float | None:
    """Chi-square test: could both arms have been drawn from the same mix of users?"""
    table = np.array([[counts.arm_values(arm, s).size for s in segments] for arm in ARMS])
    if len(segments) < 2 or not table.sum(axis=1).all():
        return None  # one kind of user, or an empty arm: there is no mix to compare
    return float(f"{stats.chi2_contingency(table).pvalue:.4g}")


def _grouping(counts: Counts, overall: dict) -> tuple[set[str], dict]:
    """One way of splitting users: per-segment effects, mix, and whether the mix misleads."""
    adjusted = stratified(counts)
    present = sorted(set(counts.segment))
    per_segment = {}
    for segment in present:
        users = {arm: counts.arm_values(arm, segment).size for arm in ARMS}
        entry = {"users": users,
                 "share_of_arm": {arm: round(users[arm] / overall["users"][arm], 4) for arm in ARMS}}
        try:
            result = compare(*(counts.arm_values(arm, segment) for arm in ARMS))
            entry |= {k: result[k] for k in ("difference", "ci_low", "ci_high", "conclusion")}
        except InsufficientData as e:
            entry["conclusion"] = "insufficient_data"
            entry["reason"] = e.reason
        per_segment[segment] = entry

    mix_p = _mix_p_value(counts, present)
    mix_differs = mix_p is not None and mix_p < config.ALPHA
    flips = overall["difference"] * adjusted["difference"] < 0
    # A different mix alone is not the paradox. Either it changes what we would conclude, or
    # (when something else keeps the result up) it accounts for most of a real headline.
    changes_conclusion = mix_differs and (flips or overall["conclusion"] != adjusted["conclusion"])
    removed = None
    if overall["conclusion"] != "cannot_tell":
        removed = round((overall["difference"] - adjusted["difference"]) / overall["difference"], 4)
    mostly_mix = (removed is not None and removed > config.MIX_EXPLAINS_SHARE
                  and mix_p is not None and mix_p < config.STRONG_MIX_ALPHA)
    detected = changes_conclusion or mostly_mix
    flags = {name for name, on in (
        ("mix_differs_between_arms", mix_differs),
        ("direction_flips", flips),
        ("simpson_detected", detected),
        ("segments_excluded", adjusted["share_of_users_covered"] < 1),
        ("unknown_segment_values", "other" in present)) if on}
    return flags, {
        "adjusted_for_mix": {k: adjusted[k] for k in KEEP},
        "mix_p_value": mix_p,
        "share_of_headline_removed_by_mix": removed,
        "segments": per_segment,
        "simpson_detected": detected,
    }


@analysis_tool("segment_breakdown")
def segment_breakdown(con: duckdb.DuckDBPyConnection, exp_id: str, metric: str | None = None,
                      data: str = "raw", days: str = "all") -> tuple[list[str], dict]:
    """Checks every grouping at once, so a mix problem cannot hide in the one not looked at."""
    flags: set[str] = set()
    groupings, overall = {}, None
    for by in config.SEGMENTS:
        counts = load_counts(con, exp_id, metric, by, data, days)
        if overall is None:  # the same users whichever way they are split
            overall = compare(counts.arm_values("control"), counts.arm_values("treatment"))
        found, groupings[by] = _grouping(counts, overall)
        flags |= found
    if counts.events_ignored:
        flags.add("events_ignored")
    found_in = [by for by, g in groupings.items() if g["simpson_detected"]]
    return sorted(flags), {
        "metric": counts.metric, "unit": counts.unit,
        "corrections": {"data": data, "days": days}, "events_ignored": counts.events_ignored,
        "overall": {k: overall[k] for k in KEEP},
        "groupings": groupings,
        "simpson_found_in": found_in,
        "simpson_detected": bool(found_in),
    }
