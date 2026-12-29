"""The steps that touch data: intake, and running the chosen check. No model here."""
from src.agent import explain, rules
from src.agent.state import GraphState
from src.tools import run_tool
from src.tools.note_check import note_check


def _run(state: GraphState, tool: str, options: dict, why: str) -> tuple[dict, list[dict]]:
    # exp_id comes from the state and is applied last, so a model cannot point a check elsewhere.
    if tool == "note_check":  # the model gave a number; the group and dates come from the record
        claim = state["facts"]["note_claims"][int(options["claim"]) - 1]
        result = note_check(state["experiment_id"], arm=claim["arm"],
                            from_date=claim["from_date"], to_date=claim["to_date"])
    else:
        result = run_tool(tool, {**options, "exp_id": state["experiment_id"]})
    item = {"tool": tool, "options": options, "result": result, "why": why}
    events = [{"type": "tool_call", "tool": tool, "options": options, "why": why},
              {"type": "evidence", "tool": tool, "options": options, "status": result["status"],
               "flags": result["flags"], "answer": explain.check_view(0, item)["answer"],
               "headline": why in ("intake", "headline result")}]
    return item, events


def intake_node(state: GraphState) -> dict:
    """Facts plus the headline number: what a dashboard would show."""
    facts, events = _run(state, "describe_experiment", {}, "intake")
    if facts["result"]["status"] != "ok":
        reason = (facts["result"]["error"] or {}).get("type") or facts["result"]["status"]
        # A rejected id is untrusted text: it must not travel on into reports or traces.
        checked = {"experiment_id": "(invalid id)"} if reason == "invalid_id" else {}
        return checked | {"status": "cannot_investigate", "facts": {}, "evidence": [],
                "verdict": rules.stopped(f"the experiment cannot be investigated ({reason})", []),
                "events": events + [{"type": "error", "kind": reason}]}
    if "users_in_both_arms" in facts["result"]["flags"]:
        reason = "the same users appear in both groups, so the groups cannot be compared"
        return {"status": "cannot_investigate", "facts": {}, "evidence": [facts],
                "verdict": rules.stopped(reason, []),
                "events": events + [{"type": "guardrail_block", "guard": "users_in_both_arms"}]}
    headline, more = _run(state, "effect_estimate", {}, "headline result")
    # Always run by code, so no model can skip it.
    other, extra = _run(state, "other_events_check", {}, "intake")
    evidence, before = [headline, other], rules.story([headline])
    story, revisions = rules.story(evidence), []
    events += more + extra
    if story["assessment"] != before["assessment"]:
        change = {"type": "revision", "kind": "story", "after_evidence": 1,
                  "cause": other["tool"], "before": before, "after": story}
        revisions.append(change)
        events.append(change)
    return {"facts": {**facts["result"]["numbers"], "flags": facts["result"]["flags"]},
            "evidence": evidence, "story": story, "revisions": revisions, "events": events}


def test_node(state: GraphState) -> dict:
    action = state["next_action"]
    item, events = _run(state, action["tool"], action["options"], action["why"])
    # Claim tests are limited by the number of claims (at most three), not by the check limit.
    used = state["budget"]["checks"] + (action["tool"] != "note_check")
    budget = {**state["budget"], "checks": used}
    return {"evidence": state["evidence"] + [item], "budget": budget, "next_action": None,
            "events": events}
