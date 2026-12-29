"""How big is the treatment-control difference, and could it be luck?"""
import duckdb
import numpy as np
from scipy import stats

from src import config
from src.tools.common import InsufficientData, ToolError, analysis_tool
from src.tools.data import ARMS, Counts, load_counts

ADJUSTMENTS = ("none", "user_mix")


def rounded(value: float) -> float:
    return float(f"{value:.6g}")


def _summary(control_mean: float, difference: float, low: float, high: float, p: float) -> dict:
    if low > 0:
        conclusion = "treatment_higher"
    elif high < 0:
        conclusion = "treatment_lower"
    else:
        conclusion = "cannot_tell"
    return {
        "difference": rounded(difference),
        "ci_low": rounded(low),
        "ci_high": rounded(high),
        "confidence_level": 1 - config.ALPHA,
        # Undefined when control did nothing at all: report null, not infinity.
        "relative_lift": rounded(difference / control_mean) if control_mean else None,
        "p_value": float(f"{p:.4g}"),
        "conclusion": conclusion,
    }


def compare(control: np.ndarray, treatment: np.ndarray) -> dict:
    """Welch comparison of events per user (the arms may differ in spread)."""
    if min(control.size, treatment.size) < config.MIN_USERS_PER_ARM:
        raise InsufficientData("too few users in at least one arm")
    if np.ptp(control) == 0 and np.ptp(treatment) == 0:
        raise InsufficientData("the metric does not vary between users, so luck cannot be measured")
    test = stats.ttest_ind(treatment, control, equal_var=False)
    interval = test.confidence_interval(1 - config.ALPHA)
    return {"users": {"control": control.size, "treatment": treatment.size},
            "control_mean": rounded(control.mean()), "treatment_mean": rounded(treatment.mean()),
            **_summary(control.mean(), treatment.mean() - control.mean(),
                       interval.low, interval.high, test.pvalue)}


def usable_segments(counts: Counts) -> list[str]:
    """Segments with enough users in both arms to be compared."""
    return [s for s in sorted(set(counts.segment))
            if min(counts.arm_values(arm, s).size for arm in ARMS) >= config.MIN_USERS_PER_ARM]


def stratified(counts: Counts) -> dict:
    """Compare within each segment, then combine using the same weights for both arms."""
    segments = usable_segments(counts)
    if not segments:
        raise InsufficientData("no segment has enough users in both arms to compare like with like")
    sizes = np.array([(counts.segment == s).sum() for s in segments], dtype=float)
    weights = sizes / sizes.sum()
    pairs = [[counts.arm_values(arm, s) for arm in ARMS] for s in segments]
    control_mean = sum(w * c.mean() for w, (c, _) in zip(weights, pairs))
    difference = sum(w * (t.mean() - c.mean()) for w, (c, t) in zip(weights, pairs))
    error = np.sqrt(sum(w ** 2 * (c.var(ddof=1) / c.size + t.var(ddof=1) / t.size)
                        for w, (c, t) in zip(weights, pairs)))
    if error == 0:
        raise InsufficientData("the metric does not vary between users, so luck cannot be measured")
    margin = stats.norm.ppf(1 - config.ALPHA / 2) * error  # every segment has 30+ users per arm
    return {"segments_used": segments,
            "share_of_users_covered": rounded(sizes.sum() / counts.n.size),
            "control_mean": rounded(control_mean),
            **_summary(control_mean, difference, difference - margin, difference + margin,
                       2 * stats.norm.sf(abs(difference) / error))}


@analysis_tool("effect_estimate")
def effect_estimate(con: duckdb.DuckDBPyConnection, exp_id: str, metric: str | None = None,
                    data: str = "raw", days: str = "all", adjust: str = "none",
                    by: str = "platform") -> tuple[list[str], dict]:
    """Treatment vs control, with any combination of corrections stacked."""
    if adjust not in ADJUSTMENTS:
        raise ToolError("invalid_argument")
    counts = load_counts(con, exp_id, metric, by, data, days)
    if adjust == "user_mix":
        result = {"adjusted_for": by, **stratified(counts)}
    else:
        result = compare(counts.arm_values("control"), counts.arm_values("treatment"))
    flags = [result["conclusion"]]
    if counts.events_ignored:
        flags.append("events_ignored")
    if result.get("share_of_users_covered", 1) < 1:
        flags.append("segments_excluded")
    if data == "cleaned":
        result |= {"events_removed": counts.events_removed, "hours_excluded": counts.hours_excluded}
    return flags, {"metric": counts.metric, "unit": counts.unit,
                   "corrections": {"data": data, "days": days, "adjust": adjust},
                   "events_ignored": counts.events_ignored, **result}
