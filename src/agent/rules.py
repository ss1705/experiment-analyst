"""Fixed rules: what the evidence shows, and which conclusions it can support."""
from src.agent.state import Evidence, PlanItem

# cause -> (tool that detects it, flag that tool raises)
CAUSES = {
    "srm": ("srm_check", "srm_detected"),
    "logging_bug": ("logging_check", "logging_anomaly"),
    "simpson": ("segment_breakdown", "simpson_detected"),
    "novelty": ("novelty_check", "novelty_detected"),
}
# A second way to raise a cause: the unmeasured events differ inside one slice and not elsewhere.
LOCATED = ("slice_check", "difference_located")
UNEXPLAINED = "other_events_differ"
CONFIDENCE = ("low", "medium", "high")
# Signs that the data itself is damaged. Any of them rules out "trustworthy".
DATA_WARNINGS = frozenset({
    "events_ignored", "unknown_arm_values", "unknown_segment_values", "segments_excluded",
    "duplicates_present", "rows_without_id", "unknown_event_types", "silent_hours", "empty_arm",
    UNEXPLAINED})
# fixable cause -> the effect_estimate setting that corrects it (a broken split has none)
CORRECTION = {"logging_bug": ("data", "cleaned"), "novelty": ("days", "later"),
              "simpson": ("adjust", "user_mix")}


def _on_primary_metric(item: Evidence) -> bool:
    return "metric" not in item["options"]  # the default metric is never recorded


def flagged(evidence: list[Evidence]) -> dict[str, list[int]]:
    """Causes some check on the primary metric has flagged, with the evidence numbers."""
    found: dict[str, list[int]] = {}
    for number, item in enumerate(evidence):
        for cause, (tool, flag) in CAUSES.items():
            if item["tool"] == tool and _on_primary_metric(item) and flag in item["result"]["flags"]:
                found.setdefault(cause, []).append(number)
        if item["tool"] == LOCATED[0] and LOCATED[1] in item["result"]["flags"]:
            found.setdefault("logging_bug", []).append(number)
    return found


def located_only(evidence: list[Evidence]) -> bool:
    """A logging bug known only from where the unmeasured events differ: cleaning cannot fix it."""
    numbers = flagged(evidence).get("logging_bug", [])
    return bool(numbers) and all(evidence[n]["tool"] == LOCATED[0] for n in numbers)


def others_differ(evidence: list[Evidence]) -> bool:
    return any(UNEXPLAINED in e["result"]["flags"] for e in evidence)


def _full_runs(evidence: list[Evidence]) -> list[Evidence]:
    """Checks on the primary metric with no filter: only these show a cause was looked for."""
    return [e for e in evidence if not e["options"]
            and any(e["tool"] == tool for tool, _ in CAUSES.values())]


def cleared(evidence: list[Evidence]) -> set[str]:
    """Causes whose full check produced a usable result (flagged or not)."""
    return {cause for cause, (tool, _) in CAUSES.items()
            if any(e["tool"] == tool and e["result"]["status"] == "ok" for e in _full_runs(evidence))}


def not_run(evidence: list[Evidence]) -> list[str]:
    """Causes whose full check has not been tried at all."""
    ran = {e["tool"] for e in _full_runs(evidence)}
    return [cause for cause, (tool, _) in CAUSES.items() if tool not in ran]


def data_warnings(evidence: list[Evidence]) -> list[str]:
    return sorted({flag for e in evidence if _on_primary_metric(e)
                   for flag in e["result"]["flags"] if flag in DATA_WARNINGS})


def _matching_estimates(causes: list[str], evidence: list[Evidence]) -> tuple[dict, list[int]]:
    """The corrections the claimed causes need, and the estimates applying exactly those."""
    needed = dict(CORRECTION[c] for c in causes if c in CORRECTION)
    groupings = {by for e in evidence if e["tool"] == "segment_breakdown"
                 for by in e["result"]["numbers"].get("simpson_found_in", [])}
    matches = [number for number, e in enumerate(evidence)
               if e["tool"] == "effect_estimate"
               # no extra correction and no other metric
               and {k: v for k, v in e["options"].items() if k != "by"} == needed
               and ("adjust" not in needed or not groupings
                    or e["options"].get("by", "platform") in groupings)]
    return needed, matches


def _needs_correction(causes: list[str], evidence: list[Evidence]) -> bool:
    if "srm" in causes or ("logging_bug" in causes and located_only(evidence)):
        return False  # no valid corrected number exists
    return bool(set(causes) & set(CORRECTION))


def is_repeat(tool: str, options: dict, evidence: list[Evidence]) -> bool:
    """Tools are deterministic, so an exact repeat adds nothing. One retry is allowed after an
    error, which may have been temporary."""
    earlier = [e["result"]["status"] for e in evidence
               if e["tool"] == tool and e["options"] == options]
    return bool(earlier) and (earlier != ["error"])


def update_plan(plan: list[PlanItem], evidence: list[Evidence]) -> list[PlanItem]:
    found, ran = flagged(evidence), {e["tool"] for e in _full_runs(evidence)}
    usable = cleared(evidence)
    updated = []
    for item in plan:
        cause, status = item["check"], item["status"]
        if cause in CAUSES:
            if cause in found:
                status = "supported"
            elif cause in usable:
                status = "refuted"
            elif CAUSES[cause][0] in ran:
                status = "inconclusive"
        elif any(cause == f"followup:{e['tool']}" for e in evidence[1:]):
            status = "done"
        updated.append({**item, "status": status})
    return updated


def story(evidence: list[Evidence]) -> dict:
    """The working conclusion. A change here is a revision."""
    found, usable = flagged(evidence), cleared(evidence)
    headline = evidence[0]["result"]["numbers"].get("conclusion", "unknown") if evidence else "unknown"
    if found or others_differ(evidence):
        assessment = "headline in doubt"
    elif len(usable) < len(CAUSES):
        assessment = "headline stands so far"
    else:
        assessment = "no problem found"
    return {"headline": headline, "problems": sorted(found), "assessment": assessment}


def ladder(causes: list[str], evidence: list[Evidence]) -> tuple[str, str | None]:
    """The verdict, and for "cannot tell" which kind. PLANNING.md 3.7 is the definition:
    the first step that applies wins. Change it only through a decision card."""
    found, usable = flagged(evidence), cleared(evidence)
    headline = evidence[0]["result"] if evidence else {"status": "none"}
    if not usable and not found:                                   # 1. nothing can be judged
        return "inconclusive", "not_judged"
    if causes:                                                     # 2. an accepted problem
        return "not_trustworthy", None
    if (found or data_warnings(evidence) or len(usable) < len(CAUSES)
            or headline["status"] != "ok"):                        # 3. doubted or unanswered
        return "inconclusive", "not_judged"
    if headline["numbers"].get("conclusion") not in ("treatment_higher", "treatment_lower"):
        return "inconclusive", "no_clear_difference"               # 4. could be luck
    return "trustworthy", None                                     # 5. checked, clean, clear


def reviewer_verdict(labels: list[str]) -> dict:
    """PLANNING.md 3.7: a reviewer's correction replaces the result."""
    healthy = labels == ["genuine"]
    return {"labels": labels, "trust": "trustworthy" if healthy else "not_trustworthy",
            "cannot_tell_reason": None, "corrected_estimate": None}


def needs_check(proposal: dict, evidence: list[Evidence]) -> bool:
    """For a rejected proposal: can it only be satisfied by running another check?"""
    causes = proposal.get("causes")
    if not isinstance(causes, list) or any(c not in CAUSES for c in causes):
        return False
    return bool(not_run(evidence)) or (
        not set(causes) - set(flagged(evidence)) and _needs_correction(causes, evidence)
        and not _matching_estimates(causes, evidence)[1])


def check_conclusion(proposal: dict, evidence: list[Evidence]) -> str | None:
    """Return why a proposed conclusion is not allowed, or None if it is. The model proposes
    which problems it accepts; `ladder` decides the verdict."""
    causes = proposal.get("causes")
    if (proposal.get("confidence") not in CONFIDENCE or not isinstance(causes, list)
            or any(c not in CAUSES for c in causes)):
        return "causes or confidence are not in the allowed form"
    if not_run(evidence):
        return ("run every problem check, with no options, before concluding; not yet run: "
                f"{not_run(evidence)}")
    unsupported = sorted(set(causes) - set(flagged(evidence)))
    if unsupported:
        return f"no check has flagged {unsupported}; a cause needs a flag from its check"
    if _needs_correction(causes, evidence):
        needed, matches = _matching_estimates(causes, evidence)
        usable = [i for i in matches if evidence[i]["result"]["status"] == "ok"]
        if not matches:
            return (f"first run effect_estimate with exactly {needed} and the default metric (for "
                    "adjust, set by to a grouping in simpson_found_in), then cite it")
        if usable and proposal.get("corrected_estimate_evidence") not in usable:
            return f"corrected_estimate_evidence must be one of {usable}, which apply {needed}"
    return None


def _estimate(trust: str, proposal: dict, causes: list[str],
              evidence: list[Evidence]) -> dict | None:
    """Code decides which number counts as the corrected one."""
    if trust == "trustworthy":
        index = 0  # nothing to correct: the headline is the estimate
    elif _needs_correction(causes, evidence):
        index = proposal.get("corrected_estimate_evidence")
        if index not in _matching_estimates(causes, evidence)[1]:
            return None
    else:
        return None  # a broken split, a located loss, or no claimed cause: no corrected number
    if evidence[index]["result"]["status"] != "ok":
        return None
    numbers = evidence[index]["result"]["numbers"]
    return {"evidence": index, **{k: numbers.get(k) for k in (
        "metric", "unit", "relative_lift", "difference", "ci_low", "ci_high", "conclusion",
        "corrections", "adjusted_for")}}


def accept(proposal: dict, evidence: list[Evidence]) -> dict:
    """Turn an allowed proposal into the verdict. Numbers are copied from the evidence."""
    causes = sorted(set(proposal["causes"]))
    given = proposal.get("reasons")
    reasons = sorted({i for i in given if isinstance(i, int) and 0 <= i < len(evidence)}
                     ) if isinstance(given, list) else []
    trust, why_unsure = ladder(causes, evidence)
    labels = causes or (["genuine"] if trust == "trustworthy" else [])
    return {"labels": labels, "trust": trust, "cannot_tell_reason": why_unsure,
            "confidence": proposal["confidence"], "reasons": reasons,
            "corrected_estimate": _estimate(trust, proposal, causes, evidence),
            # one line, so model text cannot pose as report headings
            "summary": " ".join(str(proposal.get("summary", "")).split())[:600], "summary_by": "model",
            # Shown to the reviewer: flags the agent decided not to count, and data damage.
            "dismissed_flags": sorted(set(flagged(evidence)) - set(causes)),
            "data_warnings": data_warnings(evidence)}


def stopped(reason: str, evidence: list[Evidence]) -> dict:
    """The verdict when the run could not finish: never a claim."""
    return {"labels": [], "trust": "inconclusive", "cannot_tell_reason": "not_judged",
            "confidence": "low", "reasons": [],
            "corrected_estimate": None, "summary": f"Investigation stopped: {reason}.",
            "summary_by": "code", "dismissed_flags": sorted(flagged(evidence)),
            "data_warnings": data_warnings(evidence)}
