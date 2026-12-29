"""What a hand-picked experiment must look like (PLANNING 8.2).

Judged only from the data and the deterministic checks, never from the agent. The generator
redraws the random noise until the look holds.
"""
from pathlib import Path

from src.agent import rules
from src.tools.effect import effect_estimate
from src.tools.logging_check import logging_check
from src.tools.novelty import novelty_check
from src.tools.segments import segment_breakdown
from src.tools.srm import srm_check

CHECKS = {"srm": srm_check, "logging_bug": logging_check, "simpson": segment_breakdown,
          "novelty": novelty_check}
# look -> the causes whose full check must raise a flag (all others must not)
FIRST_LOOK = {
    "imbalance": set(), "noisy_segment": set(), "near_win": set(), "chance_novelty": {"novelty"},
    "hidden_mix": {"logging_bug"}, "fake_fade": {"logging_bug", "novelty"},
    "real_fade": {"logging_bug", "novelty"},
}


def holds(look: str, db: Path, exp_id: str) -> bool:
    results = {cause: check(exp_id, db_path=db) for cause, check in CHECKS.items()}
    flagged = {cause for cause, (_, flag) in rules.CAUSES.items() if flag in results[cause]["flags"]}
    if any(r["status"] != "ok" for r in results.values()) or flagged != FIRST_LOOK[look]:
        return False

    def cleaned(check, cause: str) -> bool:
        return rules.CAUSES[cause][1] in check(exp_id, db_path=db, data="cleaned")["flags"]

    if look == "hidden_mix":  # the mix problem appears only once the log is cleaned
        return cleaned(segment_breakdown, "simpson")
    if look in ("fake_fade", "real_fade"):  # same first look; only the second look separates them
        return (cleaned(novelty_check, "novelty") == (look == "real_fade")
                and not cleaned(segment_breakdown, "simpson"))

    # The remaining looks are healthy: nothing damaged and a headline that could be luck.
    headline = effect_estimate(exp_id, db_path=db)["numbers"]
    damaged = any(rules.DATA_WARNINGS & set(r["flags"]) for r in results.values())
    if damaged or headline["conclusion"] != "cannot_tell":
        return False
    if look == "imbalance":
        return 0.001 <= results["srm"]["numbers"]["p_value"] < 0.01
    if look == "noisy_segment":
        return any(segment["conclusion"] == "treatment_higher"
                   for group in results["simpson"]["numbers"]["groupings"].values()
                   for segment in group["segments"].values())
    if look == "near_win":
        return headline["difference"] > 0 and 0.05 <= headline["p_value"] < 0.10
    return True  # chance_novelty: the flags and the unclear headline are the whole look
