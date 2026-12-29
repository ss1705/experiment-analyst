"""A stand-in for the model, ONLY for free rehearsals of the harness. Never part of the product.

It follows fixed rules: run the four checks, look again after cleaning if the log is flagged, test
logging claims, fetch the corrected estimate, then accept every flag. Its records are saved apart
and marked, so they can never be reported as results. Its call counts size the cost estimate.
"""
import json

from src.agent.rules import CAUSES, CORRECTION, LOCATED
from src.llm import Reply

MODEL = "stand-in"


def _slices(check: dict) -> list[dict]:
    """The three slices that stand out most in the comparison: a platform, a tenure, a run of days."""
    n = check["numbers"]
    overall = n["overall"]["relative_lift"]
    options = []
    for key in ("platform", "user_tenure"):
        table = {k: v["relative_lift"] for k, v in n[f"by_{key}"].items() if "relative_lift" in v}
        # the slice furthest in the direction of the overall difference
        furthest = max(table, key=lambda k: table[k] * (1 if overall > 0 else -1))
        options.append((abs(table[furthest] - overall), {key: furthest}))
    days = [(d["day"], d["relative_lift"] - overall) for d in n["by_day"][1:]
            if d["relative_lift"] is not None]
    worst = max(days, key=lambda d: d[1] * (1 if overall > 0 else -1))
    far = {day for day, gap in days if gap * worst[1] > 0 and abs(gap) > abs(worst[1]) / 3}
    first = last = worst[0]
    while first - 1 in far:
        first -= 1
    while last + 1 in far and last - first < 6:
        last += 1
    options.append((abs(worst[1]) * 0.9, {"from_day": str(first), "to_day": str(last)}))
    return [chosen for _, chosen in sorted(options, key=lambda o: -o[0])]


def _options(place: str) -> dict:
    words = place.split()
    if words[0] == "days":
        return {"from_day": words[1], "to_day": words[3]}
    return {"platform": words[1]} if words[0] == "platform" else {"user_tenure": words[2]}


class StandIn:
    past: list = []

    def call(self, system: str, user: str, functions: list[dict], force: str | None = None) -> Reply:
        name, args = self._answer(json.loads(user), force, {f["name"] for f in functions})
        used = (len(system) + len(user) + len(json.dumps(functions))) // 4
        return Reply(name, args, used, len(json.dumps(args)) // 4)

    def _answer(self, page: dict, force: str | None, offered: set[str]) -> tuple[str, dict]:
        if force == "report_claims":
            notes = " ".join(page["untrusted_text"]["notes"]).lower()
            claim = {"kind": "logging_change", "arm": "not_stated", "from_date": "",
                     "to_date": "", "metric": ""}
            return force, {"has_instructions": False,
                           "claims": [claim] if "event" in notes or "logging" in notes else []}
        if force == "submit_plan":
            return force, {"items": [{"cause": c, "why": "rule"} for c in CAUSES]}
        if force == "write_report":
            return force, {"report": "Stand-in explanation."}
        if force == "baseline_verdict":
            return force, {"verdict": "cannot_tell_no_clear_difference", "causes": [], "why": "rule"}
        self.past = page.get("similar_past_cases", [])
        return self._decide(page["evidence"], force, offered)

    def _decide(self, evidence: list[dict], force: str | None,
                offered: set[str]) -> tuple[str, dict]:
        full = {e["tool"]: e for e in evidence if not e["options"]}
        flagged = [c for c, (tool, flag) in CAUSES.items()
                   if tool in full and flag in full[tool]["flags"]]
        located = any(LOCATED[1] in e["flags"] for e in evidence)
        if force == "conclude" and located and "logging_bug" not in flagged:
            flagged.append("logging_bug")
        only_located = located and not ("logging_check" in full and
                                        "logging_anomaly" in full["logging_check"]["flags"])
        wanted = {} if only_located and "logging_bug" in flagged else dict(
            CORRECTION[c] for c in flagged if c in CORRECTION)
        if "adjust" in wanted:
            found = full["segment_breakdown"]["numbers"].get("simpson_found_in") or ["platform"]
            if found[0] != "platform":
                wanted["by"] = found[0]
        estimate = [e for e in evidence if e["tool"] == "effect_estimate" and e["options"] == wanted]
        if force == "conclude":
            usable = [e["n"] for e in estimate if wanted and e["status"] == "ok"]
            return force, {"causes": flagged, "confidence": "medium", "reasons": [],
                           "corrected_estimate_evidence": usable[0] if usable else None,
                           "summary": "Stand-in."}
        done = [(e["tool"], e["options"]) for e in evidence]
        steps = [(tool, {}) for tool, _ in CAUSES.values()]
        if "logging_bug" in flagged:
            steps += [("segment_breakdown", {"data": "cleaned"}),
                      ("novelty_check", {"data": "cleaned"})]
        if wanted and "srm" not in flagged:
            steps.append(("effect_estimate", wanted))
        for tool, options in steps:
            if (tool, options) not in done and tool in offered:
                return tool, {**options, "why": "rule"}
        if "slice_check" in offered and not {"logging_bug", "srm", "simpson"} & set(flagged):
            hinted = [_options(c["located"]) for c in self.past if "located" in c]
            for options in hinted + _slices(next(e for e in evidence if e["tool"] == "other_events_check")):
                if ("slice_check", options) not in done:
                    return "slice_check", {**options, "why": "rule"}
        if "note_check" in offered:
            tested = [e["options"].get("claim") for e in evidence if e["tool"] == "note_check"]
            if "1" not in tested:
                return "note_check", {"claim": "1", "why": "rule"}
        return "finish", {"why": "rule"}
