"""Sample-ratio-mismatch check: are the arm sizes plausible under the designed split?"""
import duckdb
from scipy import stats

from src import config
from src.tools.common import InsufficientData, analysis_tool

ARMS = ("control", "treatment")


@analysis_tool("srm_check")
def srm_check(con: duckdb.DuckDBPyConnection, exp_id: str) -> tuple[list[str], dict]:
    split = con.execute("SELECT design_split FROM experiments WHERE exp_id = ?", [exp_id]).fetchone()[0]
    if split is None or not 0 < split < 1:  # also rejects NaN
        raise InsufficientData("the design split is missing or not between 0 and 1")
    counts = dict(con.execute(
        "SELECT arm, COUNT(DISTINCT user_id) FROM assignments WHERE exp_id = ? GROUP BY arm",
        [exp_id]).fetchall())
    observed = [counts.get(arm, 0) for arm in ARMS]
    total = sum(observed)
    expected = [total * (1 - split), total * split]
    # The test needs enough *expected* users. Requiring observed users would hide
    # the worst mismatches, such as an arm that is nearly empty.
    if min(expected) < config.MIN_USERS_PER_ARM:
        raise InsufficientData("too few users for a sample-ratio check")
    chi_square = sum((o - e) ** 2 / e for o, e in zip(observed, expected))
    p_value = float(stats.chi2.sf(chi_square, df=1))
    detected = p_value < config.SRM_ALPHA

    flags = ["srm_detected"] if detected else []
    if set(counts) - set(ARMS):
        flags.append("unknown_arm_values")
    return flags, {
        "observed_users": dict(zip(ARMS, observed)),
        "expected_users": {arm: round(e, 1) for arm, e in zip(ARMS, expected)},
        "observed_share_treatment": round(observed[1] / total, 4),
        "design_split_treatment": split,
        "chi_square": round(chi_square, 4),
        "p_value": float(f"{p_value:.4g}"),
        "threshold": config.SRM_ALPHA,
        "srm_detected": detected,
    }
