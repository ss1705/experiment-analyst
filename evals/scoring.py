"""How one verdict is scored against the answer key, following the verdict ladder (PLANNING 3.7)."""


CLEAR = ("treatment_higher", "treatment_lower")  # the 95 % range excludes zero


def is_decoy(labels: list[str], headline: dict) -> bool:
    """PLANNING.md 5.2. `headline`: the numbers of the raw primary effect estimate."""
    planted = labels != ["genuine"] and not labels[0].startswith("edge:")  # edge cases are unscored
    return planted and headline.get("conclusion") in CLEAR


def score_verdict(labels: list[str], true_effect: float | None, headline_clear: bool,
                  verdict: dict) -> dict:
    """`headline_clear`: the raw primary difference is too large to be luck."""
    trust, claimed = verdict["trust"], set(verdict["labels"]) - {"genuine"}
    no_clear = verdict.get("cannot_tell_reason") == "no_clear_difference"
    if labels != ["genuine"]:  # a planted defect
        return {"correct": trust == "not_trustworthy" and claimed == set(labels),
                "expected": "not_trustworthy", "false_alarm": False, "false_trust": False,
                "missed_defect": trust == "trustworthy",
                "cautious_miss": trust == "inconclusive"}
    expected = "trustworthy" if headline_clear and true_effect != 0 else "no_clear_difference"
    return {"correct": trust == "trustworthy" if expected == "trustworthy" else no_clear,
            "expected": expected, "false_alarm": bool(claimed),
            "false_trust": trust == "trustworthy" and true_effect == 0,
            "missed_defect": False, "cautious_miss": False}
