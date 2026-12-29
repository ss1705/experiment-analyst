"""Plain-English view of the evidence and of what the agent did.

Everything here is written by code from tool results and the trace, so a reviewer can trust the
numbers. The only model text passed through is each check's stated reason, labelled as such.
"""
from src.agent import rules

CAUSE_NAMES = {"srm": "Broken split", "logging_bug": "Logging bug", "simpson": "User mix misleads",
               "novelty": "Fading lift", "genuine": "Healthy result"}
VERDICTS = {  # the two kinds of "cannot tell" are worded differently on purpose (PLANNING 3.7)
    "trustworthy": "TRUST", "not_trustworthy": "DO NOT TRUST",
    "not_judged": "CANNOT TELL - could not judge, or a finding is in doubt",
    "no_clear_difference": "CANNOT TELL - checked, but no clear difference"}
QUESTIONS = {"effect_estimate": "Is the new design higher?", "srm_check": "Were users split as planned?",
             "logging_check": "Is the event log sound?", "segment_breakdown": "Does the user mix mislead?",
             "novelty_check": "Does the lift fade over time?", "describe_experiment": "Basic facts",
             "note_check": "Does the data show the logging change a note claims?",
             "other_events_check": "Do the events this test does not measure agree between the groups?",
             "slice_check": "Is that difference confined to one slice?"}
WARNING_NAMES = {
    "events_ignored": "some events were outside the allowed dates", "silent_hours": "no events for hours",
    "duplicates_present": "some records appear twice", "rows_without_id": "records without an id",
    "unknown_event_types": "unrecognised event types", "unknown_arm_values": "unrecognised group names",
    "unknown_segment_values": "unrecognised user types", "segments_excluded": "some user types too small to compare",
    "empty_arm": "a group has no users",
    "other_events_differ": "the events this test does not measure also differ between the groups"}
CONCLUSIONS = {"treatment_higher": "higher with the new design", "treatment_lower": "lower with the new design",
               "cannot_tell": "cannot tell"}


# What an option means, in words. The raw setting names (data=cleaned) never reach a reader.
OPTION_WORDS = {("data", "cleaned"): "duplicate records and silent hours removed",
                ("days", "later"): "later days only", ("adjust", "user_mix"): "like with like"}
CORRECTION_WORDS = {("data", "cleaned"): "duplicate records and silent hours removed",
                    ("days", "later"): "only the days after each user's first week",
                    ("adjust", "user_mix"): "compared like with like"}


def metric_name(metric: str | None) -> str:
    return (metric or "the metric").replace("_", " ")


def option_phrase(options: dict) -> str:
    """' (plain words)' for the settings a check ran with, or nothing for a plain run."""
    words = []
    for key, value in options.items():
        if key == "claim":
            words.append(f"note claim {value}")
        elif key == "by":
            words.append(f"by {str(value).replace('_', ' ')}")
        elif key == "metric":
            words.append(f"on {metric_name(value)}")
        elif key in ("platform", "user_tenure"):
            words.append(f"{key.replace('_', ' ')} {value}")
        elif key == "from_day":
            words.append(f"days {value} to {options.get('to_day')}")
        elif (key, value) in OPTION_WORDS:
            words.append(OPTION_WORDS[key, value])
    return f" ({', '.join(words)})" if words else ""


def percent(value: float | None) -> str:
    return "undefined" if value is None else format(value, "+.1%")


def number(value: float) -> str:
    return format(value, "+.3g")


def chance(p: float) -> str:
    """A p-value in words, keeping the exact value alongside."""
    if p < 1e-6:
        words = "less than 1 in 1,000,000"
    elif p < 0.01:
        words = f"about 1 in {round(1 / p):,}"
    else:
        words = f"about {p * 100:.0f} in 100"
    return f"{words} (p = {p:.2g})"


def _effect_line(label: str, n: dict) -> str:
    return (f"{label}: {percent(n['relative_lift'])}; difference {number(n['difference'])} "
            f"(95% range {number(n['ci_low'])} to {number(n['ci_high'])}); "
            f"{CONCLUSIONS[n['conclusion']]}")


def _cleaning(n: dict) -> list[str]:
    if not (n.get("events_removed") or n.get("hours_excluded")):
        return []
    return [f"Cleaning removed {n['events_removed']:,} records and {n['hours_excluded']} silent hours"]


def _figures(tool: str, n: dict) -> list[str]:
    """The numbers behind one successful check."""
    if tool == "effect_estimate":
        lines = [_effect_line(f"{metric_name(n['metric'])} ({n['unit']})", n)]
        if "users" in n:  # the like-with-like estimate has no single pair of averages
            lines.append(f"Average: old design {n['control_mean']:.3g} ({n['users']['control']:,} users), "
                         f"new design {n['treatment_mean']:.3g} ({n['users']['treatment']:,} users)")
        return lines + _cleaning(n)
    if tool == "srm_check":
        users = n["observed_users"]
        planned = round(n["design_split_treatment"] * 100)
        return [f"Planned {n['design_split_treatment']:.0%} in the new design (a {planned}/{100 - planned} "
                f"design); observed "
                f"{n['observed_share_treatment']:.1%} ({users['treatment']:,} of "
                f"{sum(users.values()):,} users)",
                f"Chance a fair split looks this uneven: {chance(n['p_value'])}; flagged below "
                f"{n['threshold']}"]
    if tool == "logging_check":
        lines = [f"{'Old' if arm == 'control' else 'New'} design: {a['event_rows']:,} records, "
                 f"{a['duplicate_rows']:,} saved twice, {a['missing_hours']} silent hours"
                 for arm, a in n["arms"].items()]
        return lines + [f"Hours silent in both groups: {n['hours_silent_in_both_arms']}; unrecognised "
                        f"records: {n['rows_of_unknown_event_type']}"]
    if tool == "segment_breakdown":
        lines = [_effect_line("Headline", n["overall"])]
        for by, group in n["groupings"].items():
            p = group["mix_p_value"]
            lines.append(_effect_line(f"Like with like, by {by.replace('_', ' ')}",
                                      group["adjusted_for_mix"])
                         + (f"; chance of this mix difference by luck: {chance(p)}" if p is not None else ""))
        return lines
    if tool == "novelty_check":
        lines = [f"Lead per user per day: first 3 days {number(n['early_days']['difference'])}, "
                 f"days 5-7 {number(n['late_days']['difference'])}",
                 f"Change per day {number(n['trend_slope_per_day'])}; chance of such a trend by luck: "
                 f"{chance(n['trend_p_value'])}"]
        return lines + _cleaning(n)
    if tool == "other_events_check":
        lines = [f"{metric_name(n['metric'])}: new design {percent(n['overall']['relative_lift'])} against "
                 f"old; chance of such a difference by luck: {chance(n['overall']['p_value'])}; flagged "
                 f"below {n['threshold']}"]
        for by in ("by_platform", "by_user_tenure"):
            lines.append(f"{by.removeprefix('by_').replace('_', ' ').capitalize()}: " + ", ".join(
                f"{name} {percent(v['relative_lift'])}" for name, v in n[by].items() if "relative_lift" in v))
        return lines + ["By day: " + ", ".join(f"day {d['day']} {percent(d['relative_lift'])}"
                                               for d in n["by_day"])]
    if tool == "slice_check":
        return [f"{label}: new design {percent(part['relative_lift'])} against old in "
                f"{metric_name(n['metric'])}; chance by luck: {chance(part['p_value'])}"
                for label, part in ((f"Inside {n['slice']}", n["inside"]), ("Everywhere else", n["elsewhere"]))]
    if tool == "note_check":
        return [f"Looked at {n['from_date']} to {n['to_date']}, group: {n['arm'].replace('_', ' ')}"] + [
            f"{'Old' if arm == 'control' else 'New'} design: {a['event_rows']:,} records, "
            f"{a['duplicate_rows']:,} saved twice, {a['silent_hours']} silent hours"
            for arm, a in n["arms"].items()]
    return []


def _deciding(tool: str, n: dict) -> str:
    """The one number that settles a check, for the short published report."""
    if tool == "effect_estimate":
        return percent(n["relative_lift"])  # the answer beside it already says what it means
    if tool == "srm_check":
        return (f"{n['observed_share_treatment']:.1%} in the new design, "
                f"{n['design_split_treatment']:.0%} planned")
    if tool == "logging_check":
        arms = n["arms"].values()
        return (f"{sum(a['duplicate_rows'] for a in arms):,} records saved twice, "
                f"{sum(a['missing_hours'] for a in n['arms'].values())} silent hours in one group, "
                f"{n['hours_silent_in_both_arms']} in both")
    if tool == "segment_breakdown":
        if not n["simpson_found_in"]:
            return "the user mix does not change the answer"
        by = n["simpson_found_in"][0]
        return (f"{percent(n['overall']['relative_lift'])} becomes "
                f"{percent(n['groupings'][by]['adjusted_for_mix']['relative_lift'])} like with like "
                f"(by {by.replace('_', ' ')})")
    if tool == "novelty_check":
        if n["novelty_detected"]:
            return (f"lead per user per day {number(n['early_days']['difference'])} at first, "
                    f"{number(n['late_days']['difference'])} later")
        return f"chance of this trend by luck: {chance(n['trend_p_value'])}"
    if tool == "other_events_check":
        return (f"{metric_name(n['metric'])} {percent(n['overall']['relative_lift'])} with the new design")
    if tool == "slice_check":
        return (f"{n['slice']}: {percent(n['inside']['relative_lift'])} inside, "
                f"{percent(n['elsewhere']['relative_lift'])} elsewhere")
    if tool == "note_check":
        found = "; ".join(n["found"]).replace("control", "old design").replace("treatment", "new design")
        first, last = n["from_date"], n["to_date"]
        return found or "nothing unusual " + (f"on {first}" if first == last else f"from {first} to {last}")
    return ""


def _group(number_: int, tool: str, options: dict) -> str:
    """Where a check sits on the page: the headline, a required check, a note claim's test, or a
    second look taken after a problem was found."""
    if number_ == 0:
        return "headline"
    if tool == "note_check":
        return "claim"
    if tool in ("other_events_check", "slice_check"):
        return "other"
    required = any(tool == detector for detector, _ in rules.CAUSES.values())
    return "required" if required and not options else "again"


def check_view(number_: int, item: dict) -> dict:
    tool, result, options = item["tool"], item["result"], item["options"]
    question = QUESTIONS.get(tool, tool) + option_phrase(options)
    figures, state = [], "ok"
    if result["status"] != "ok":
        state, answer = "unknown", "Could not be judged"
        figures = [result["numbers"].get("reason") or "The check failed."]
        key = figures[0]
    else:
        figures = _figures(tool, result["numbers"])
        key = _deciding(tool, result["numbers"])
        cause = next((c for c, (t, _) in rules.CAUSES.items() if t == tool), None)
        if cause and rules.CAUSES[cause][1] in result["flags"]:
            state, answer = "problem", "Problem found"
        elif cause:
            answer = "No problem found"
        elif tool == "effect_estimate":
            answer = CONCLUSIONS[result["numbers"]["conclusion"]].capitalize()
        elif tool == "other_events_check":
            differ = rules.UNEXPLAINED in result["flags"]
            state, answer = ("problem", "They differ") if differ else ("ok", "No clear difference")
        elif tool == "slice_check":
            there = rules.LOCATED[1] in result["flags"]
            state, answer = ("problem", "Yes, only there") if there else ("ok", "Not only there")
        elif tool == "note_check":
            answer = ("The data shows logging trouble there" if result["numbers"]["trouble_found"]
                      else "The data shows no logging trouble there")
        else:
            answer = "Recorded"
    warnings = [WARNING_NAMES[f] for f in result["flags"] if f in WARNING_NAMES]
    if warnings:
        figures.append("Data warning: " + "; ".join(warnings))
        key += f"; data warning: {'; '.join(warnings)}"
    return {"n": number_, "tool": tool, "question": question, "answer": answer, "state": state,
            "key": key, "figures": figures, "why": item["why"], "group": _group(number_, tool, options)}


def _located(n: dict) -> str:
    return (f"{metric_name(n['metric'])}, which this test does not measure, differ in {n['slice']} "
            f"({percent(n['inside']['relative_lift'])} with the new design) and not elsewhere "
            f"({percent(n['elsewhere']['relative_lift'])})")


def _reason(cause: str, index: int, n: dict) -> str:
    if cause == "logging_bug" and "located" in n:
        detail = f"records appear to be missing or extra in one place: {_located(n)}"
    elif cause == "srm":
        detail = (f"users were not divided between the designs as planned (planned "
                  f"{n['design_split_treatment']:.0%} in the new design, observed "
                  f"{n['observed_share_treatment']:.1%})")
    elif cause == "logging_bug":
        arms = n["arms"].values()
        detail = (f"the event log is damaged ({sum(a['duplicate_rows'] for a in arms):,} records saved "
                  f"twice, {sum(a['missing_hours'] for a in n['arms'].values())} silent hours in one group)")
    elif cause == "simpson":
        by = n["simpson_found_in"][0]
        fair = n["groupings"][by]["adjusted_for_mix"]
        detail = (f"the groups contain different kinds of users; against a headline of "
                  f"{percent(n['overall']['relative_lift'])}, comparing like with like (by "
                  f"{by.replace('_', ' ')}) gives {percent(fair['relative_lift'])} "
                  f"({CONCLUSIONS[fair['conclusion']]})")
    else:
        detail = (f"the lead shrinks as users get used to the design ({number(n['early_days']['difference'])} "
                  f"per user per day at first, {number(n['late_days']['difference'])} later)")
    return f"{CAUSE_NAMES[cause]}: {detail} [{index}]"


def _where(counts: dict[str, int]) -> str:
    named = ["old design" if arm == "control" else "new design" for arm, n in counts.items() if n]
    return " in both groups" if len(named) == 2 else f" in the {named[0]} group" if named else ""


def _plain_cause(cause: str, n: dict) -> str:
    """One plain sentence for a problem that was found, with its key numbers."""
    if cause == "srm":
        return (f"Users were not split as planned: {n['observed_share_treatment']:.1%} got the new "
                f"design, {n['design_split_treatment']:.0%} were planned.")
    if cause == "logging_bug" and "located" in n:
        return f"Records appear to be missing or extra in one place: {_located(n)}."
    if cause == "logging_bug":
        duplicates = {a: v["duplicate_rows"] for a, v in n["arms"].items()}
        silent = {a: v["missing_hours"] for a, v in n["arms"].items()}
        parts = []
        if sum(duplicates.values()):
            parts.append(f"{sum(duplicates.values()):,} records were saved twice{_where(duplicates)}")
        if sum(silent.values()):
            parts.append(f"{sum(silent.values())} hours had no events{_where(silent)}")
        if n["hours_silent_in_both_arms"]:
            parts.append(f"{n['hours_silent_in_both_arms']} hours had no events in both groups")
        return "The event log is damaged" + (": " + " and ".join(parts) if parts else "") + "."
    if cause == "simpson":
        by = n["simpson_found_in"][0]
        fair = n["groupings"][by]["adjusted_for_mix"]
        return ("The two groups contain different kinds of users: the headline of "
                f"{percent(n['overall']['relative_lift'])} becomes {percent(fair['relative_lift'])} "
                "when compared like with like.")
    return "The lead fades as users get used to the design."


def banner(verdict: dict, evidence: list[dict]) -> str:
    """The one sentence under the result, in plain words. The numbers are in the reasons too."""
    found = rules.flagged(evidence)
    causes = [c for c in verdict["labels"] if c in found]
    if causes:
        return " ".join(_plain_cause(c, evidence[found[c][0]]["result"]["numbers"]) for c in causes)
    if verdict["trust"] == "trustworthy":
        return "Nothing is wrong, and the difference is clear."
    if verdict.get("cannot_tell_reason") == "no_clear_difference":
        return "Nothing is wrong, but the difference could easily be luck."
    return "A finding is in doubt, or something could not be checked."


def headline(evidence: list[dict]) -> str:
    result = evidence[0]["result"] if evidence else {}
    if result.get("status") != "ok" or "relative_lift" not in result.get("numbers", {}):
        return "no headline number is available"
    n = result["numbers"]
    return (f"new design {percent(n['relative_lift'])} in {metric_name(n['metric'])} "
            f"({CONCLUSIONS[n['conclusion']]}) [0]")


def numbers(verdict: dict, evidence: list[dict]) -> dict:
    """The two numbers at the top of the page: as reported, and after correcting the problem."""
    head = evidence[0]["result"] if evidence else {}
    if head.get("status") != "ok" or "relative_lift" not in head.get("numbers", {}):
        return {"reported": None, "corrected": None}
    n = head["numbers"]
    reported = {"label": "As reported [0]", "value": percent(n["relative_lift"]),
                "note": f"{metric_name(n['metric'])}, {CONCLUSIONS[n['conclusion']]}"}
    estimate = verdict.get("corrected_estimate")
    if not estimate or verdict["trust"] == "trustworthy" or estimate.get("relative_lift") is None:
        return {"reported": reported, "corrected": None}  # nothing was corrected
    fixes = [CORRECTION_WORDS[pair] for pair in (estimate.get("corrections") or {}).items()
             if pair in CORRECTION_WORDS]
    by = (estimate.get("adjusted_for") or "").replace("_", " ")
    note = ", ".join(fixes) + (f" (by {by})" if by and "adjust" in str(estimate.get("corrections")) else "")
    corrected = {"label": f"After correcting the problem [{estimate['evidence']}]",
                 "value": percent(estimate["relative_lift"]),
                 "note": f"{note}; {CONCLUSIONS[estimate['conclusion']]}; treat as provisional"}
    return {"reported": reported, "corrected": corrected}


def verdict_title(verdict: dict) -> str:
    return VERDICTS[verdict.get("cannot_tell_reason") or verdict["trust"]]


def _open_questions(verdict: dict, evidence: list[dict]) -> list[str]:
    """Why the data could not be judged: doubted findings, damage, unanswered checks."""
    found = rules.flagged(evidence)
    lines = [f"{CAUSE_NAMES[c]}: a check raised this and the agent doubts it [{found[c][0]}]"
             for c in verdict.get("dismissed_flags", []) if c in found]
    warnings = verdict.get("data_warnings") or []
    damage = [WARNING_NAMES.get(w, w) for w in warnings if w != rules.UNEXPLAINED]
    if damage:
        lines.append("The data looks damaged: " + "; ".join(damage) + ".")
    if rules.UNEXPLAINED in warnings:
        lines.append("Unexplained: the events this test does not measure also differ between the groups. "
                     "Missing records and a real effect on both kinds of event would look like this [1].")
    unanswered = [f"{QUESTIONS.get(e['tool'], e['tool'])} [{n}]" for n, e in enumerate(evidence)
                  if not e["options"] and e["result"]["status"] != "ok"]
    if unanswered:
        lines.append("Could not be answered: " + ", ".join(unanswered))
    return lines


def reasons(verdict: dict, evidence: list[dict]) -> list[str]:
    found = rules.flagged(evidence)
    lines = [_reason(c, found[c][0], evidence[found[c][0]]["result"]["numbers"])
             for c in verdict["labels"] if c in found]
    if lines:
        return lines
    if verdict["trust"] == "trustworthy":
        return ["All four problem checks found no problem, and the headline difference is too "
                "large to be luck alone [0]."]
    if verdict.get("cannot_tell_reason") == "no_clear_difference":
        return ["All four problem checks found no problem, but the headline difference could "
                "easily be luck [0]."]
    stopped = [verdict["summary"]] if verdict.get("summary_by") == "code" else []
    return stopped + _open_questions(verdict, evidence) or ["The data could not be judged."]


def next_step(verdict: dict) -> str:
    if verdict["trust"] == "trustworthy":
        return "The result can be used."
    if "srm" in verdict["labels"]:
        return "Find why the split went wrong and run the experiment again."
    if "other_events_differ" in verdict.get("data_warnings", []) and verdict["trust"] == "inconclusive":
        return "Do not act yet. Find out why the other events differ too: missing records, or the design."

    if verdict["trust"] == "not_trustworthy" and verdict["corrected_estimate"]:
        return "Do not use the headline. Fix the cause, and treat the corrected number as provisional."
    if verdict["trust"] == "not_trustworthy":
        return "Do not use the headline. Fix the cause before relying on any number."
    if verdict.get("cannot_tell_reason") == "no_clear_difference":
        return "Do not act yet. More users or a longer run are needed to tell the designs apart."
    return "Do not act on this result. Have an analyst resolve the open question first."
