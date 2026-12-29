"""The one judgment call, made separately: which flagged problems are real.

The judging call sees only what code lists here: a few experiment facts and the check results.
Notes, past cases, the plan and every reason the model wrote stay with the investigator, so none
of them can talk the judge into discounting a flag.
"""
import json

from src import config
from src.agent import prompts, rules
from src.agent.planner import failed_step
from src.agent.state import GraphState
from src.llm import LLMError, OpenAILLM, ask

# Anything not named here never reaches the judge, whatever is added to the facts later.
FACTS = ("start_date", "end_date", "duration_days", "primary_metric", "design_split_treatment",
         "users", "flags")


def page(state: GraphState, note: str | None = None) -> str:
    # A claim test carries the claim's group and dates, so the judge does not get it either.
    shown = {"experiment": {k: state["facts"][k] for k in FACTS if k in state["facts"]},
             "evidence": [e for e in prompts.evidence_page(state) if e["tool"] != "note_check"]}
    if note:
        shown["note"] = note
    return json.dumps(shown, separators=(",", ":"))


def judge_node(state: GraphState, llm: OpenAILLM) -> dict:
    budget, evidence = dict(state["budget"]), state["evidence"]
    rejections, events, note = state.get("judge_rejections", 0), [], None
    while True:
        try:
            reply = ask(llm, budget, prompts.judge_prompt(), page(state, note), [prompts.CONCLUDE],
                        force="conclude")
        except LLMError as e:
            failed = failed_step(e, state, budget)
            return failed | {"events": events + failed["events"]}
        problem = rules.check_conclusion(reply.args, evidence)
        if problem is None:
            verdict = rules.accept(reply.args, evidence)
            events += [{"type": "judge", "saw": "check results only", "accepted": verdict["labels"],
                        "doubted": verdict["dismissed_flags"]}, {"type": "verdict", **verdict}]
            return {"verdict": verdict, "status": "concluded", "budget": budget,
                    "judge_note": None, "events": events}
        rejections += 1
        sent_back = rules.needs_check(reply.args, evidence)  # only the investigator can run one
        events.append({"type": "guardrail_block", "guard": "conclusion_rules", "reason": problem,
                       "sent_back": sent_back})
        if rejections > config.MAX_REJECTIONS:
            return {"status": "no_conclusion", "budget": budget, "judge_note": None,
                    "verdict": rules.stopped("no allowed conclusion was reached", evidence),
                    "events": events}
        if sent_back:
            return {"judge_note": problem, "judge_rejections": rejections, "budget": budget,
                    "events": events}
        note = f"Your decision was rejected: {problem}."
