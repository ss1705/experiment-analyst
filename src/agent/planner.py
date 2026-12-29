"""The investigator: make a plan, then verify and revise after every check. It chooses checks;
judge.py decides what they mean."""
from src import config
from src.agent import prompts, rules
from src.agent.state import GraphState
from src.llm import LLMError, OpenAILLM, ask
from src.security.quarantine import untested
from src.tools import TOOLS


def failed_step(error: LLMError, state: GraphState, budget: dict) -> dict:
    """Stop honestly: record why, and claim nothing."""
    status = "budget_exhausted" if error.kind.startswith("budget") else "llm_error"
    return {"status": status, "budget": budget, "next_action": None,
            "verdict": rules.stopped(error.kind, state.get("evidence", [])),
            "events": [{"type": "error", "kind": error.kind}]}


def _without_defaults(options: dict, primary_metric: str) -> dict:
    """Drop settings that equal the default, so the same check always looks the same."""
    defaults = {"data": "raw", "days": "all", "adjust": "none", "by": "platform",
                "metric": primary_metric}
    kept = {k: v for k, v in options.items() if k not in defaults or v != defaults[k]}
    if "adjust" not in kept:
        kept.pop("by", None)  # a grouping only matters when adjusting for it
    return kept


def plan_node(state: GraphState, llm: OpenAILLM) -> dict:
    budget = dict(state["budget"])
    try:
        reply = ask(llm, budget, prompts.system_prompt(), prompts.notebook(state),
                    [prompts.PLAN_FUNCTION], force="submit_plan")
    except LLMError as e:
        return failed_step(e, state, budget)
    raw = reply.args.get("items")
    plan, seen = [], set()
    for item in raw if isinstance(raw, list) else []:
        cause = item.get("cause") if isinstance(item, dict) else None
        if cause in rules.CAUSES and cause not in seen:
            seen.add(cause)
            plan.append({"check": cause, "status": "pending",
                         "rationale": str(item.get("why", ""))[:300]})
    events = []
    missing = [c for c in rules.CAUSES if c not in seen]
    if missing:  # visible, never silent
        plan += [{"check": c, "status": "pending", "rationale": "added by code"} for c in missing]
        events.append({"type": "plan_completed_by_code", "added": missing})
    first = plan[0]
    return {"plan": plan, "budget": budget,
            "next_action": {"tool": rules.CAUSES[first["check"]][0], "options": {},
                            "why": first["rationale"]},
            "events": events + [{"type": "plan", "order": [p["check"] for p in plan]}]}


def _revise_story(state: GraphState) -> tuple[list, dict, list, list]:
    """Update the plan and working story from the newest evidence (no model involved)."""
    evidence = state["evidence"]
    plan = rules.update_plan(state["plan"], evidence)
    new_story, revisions, events = rules.story(evidence), list(state.get("revisions", [])), []
    old_story = state.get("story")
    if old_story and (old_story["problems"], old_story["assessment"]) != (
            new_story["problems"], new_story["assessment"]):
        change = {"type": "revision", "kind": "story", "after_evidence": len(evidence) - 1,
                  "cause": evidence[-1]["tool"], "before": old_story, "after": new_story}
        revisions.append(change)
        events.append(change)
    return plan, new_story, revisions, events


def verify_revise_node(state: GraphState, llm: OpenAILLM) -> dict:
    plan, story, revisions, events = _revise_story(state)
    state = {**state, "plan": plan, "story": story}
    budget, evidence = dict(state["budget"]), state["evidence"]
    base = {"plan": plan, "story": story, "revisions": revisions, "budget": budget,
            "judge_note": None}
    checks_left = config.MAX_CHECKS - budget["checks"]
    # Finishing is only offered once every problem check has run (or no check can run).
    waiting = rules.not_run(evidence)
    if not waiting and not rules.cleared(evidence):  # nothing could be judged: no model needed
        return base | {"status": "insufficient_data", "next_action": None,
                       "verdict": rules.stopped("not enough data for any check", evidence),
                       "events": events + [{"type": "guardrail_block", "guard": "not_enough_data"}]}
    checks = prompts.check_functions() if checks_left > 0 else []
    if not rules.others_differ(evidence):  # there is nothing to locate
        checks = [f for f in checks if f["name"] != "slice_check"]
    sent_back = state.get("judge_note")  # the judge needs a check that has not been run
    # A testable note claim must be tested first; these tests do not use up the check limit.
    claims = untested(state["facts"].get("note_claims", []), evidence)
    checks += [prompts.claim_function(claims)] if claims else []
    must_check = (waiting or sent_back or claims) and checks
    functions = ([] if must_check else [prompts.FINISH]) + checks
    only_finish = False
    note = f"{max(checks_left, 0)} checks remain."
    if waiting:
        note += f" Problem checks not yet run: {waiting}."
    if claims:
        note += f" Note claims not yet tested: {claims}."
    if sent_back:
        note = f"The judging step could not decide: {sent_back}. {note}"
    for _ in range(config.MAX_REJECTIONS + 1):
        try:
            reply = ask(llm, budget, prompts.system_prompt(), prompts.notebook(state, note),
                        [prompts.FINISH] if only_finish else functions)
        except LLMError as e:
            failed = failed_step(e, state, budget)
            return base | failed | {"events": events + failed["events"]}
        offered = {f["name"] for f in ([prompts.FINISH] if only_finish else functions)}
        if reply.name not in offered:  # includes finishing early, and the check limit used up
            events.append({"type": "guardrail_block", "guard": "not_offered",
                           "tool": str(reply.name)[:40]})
            only_finish = not checks
            note = "That function is not available now. " + (
                "Finish now." if only_finish else "Choose one that is offered.")
            continue
        if reply.name == "finish":
            return base | {"next_action": None, "events": events}
        why = str(reply.args.pop("why", ""))[:300]
        if reply.name == "note_check":
            number = reply.args.get("claim")
            if number not in claims:  # includes a number already tested
                events.append({"type": "guardrail_block", "guard": "not_offered",
                               "tool": reply.name})
                note = f"Pass one of these claim numbers: {claims}."
                continue
            return base | {"next_action": {"tool": reply.name, "options": {"claim": number},
                                           "why": why}, "events": events}
        allowed = {k: v for k, v in reply.args.items() if k in TOOLS[reply.name].options}
        if len(allowed) < len(reply.args):  # for example an experiment id: never used
            events.append({"type": "guardrail_block", "guard": "unknown_argument", "tool": reply.name})
        options = _without_defaults(allowed, state["facts"]["primary_metric"])
        action = {"tool": reply.name, "options": options, "why": why}
        if rules.is_repeat(reply.name, options, evidence):
            events.append({"type": "guardrail_block", "guard": "repeat_check", "tool": reply.name})
            only_finish = not waiting and not sent_back
            note = ("That check with those options has already run. " + (
                "Finish now." if only_finish else f"Run a check not yet run: {waiting or sent_back}."))
            continue
        # A check beyond the four planned defaults is an addition to the plan.
        default = any(rules.CAUSES[c][0] == reply.name for c in rules.CAUSES) and not options
        if not default:
            base["plan"] = plan + [{"check": f"followup:{reply.name}", "status": "pending",
                                    "rationale": why}]
            change = {"type": "revision", "kind": "plan", "after_evidence": len(evidence) - 1,
                      "added": reply.name, "options": options, "why": why}
            base["revisions"] = revisions + [change]
            events.append(change)
        return base | {"next_action": action, "events": events}
    return base | {"status": "no_conclusion", "next_action": None, "events": events,
                   "verdict": rules.stopped("no allowed conclusion was reached", evidence)}
