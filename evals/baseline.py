"""The comparison point: the same model, one call, no tools, no plan, no second look.

It sees what a results dashboard shows and must give a verdict on the same ladder.
"""
import json

from src.agent.rules import CAUSES
from src.llm import LLMError, OpenAILLM, ask, new_budget
from src.tools.describe import describe_experiment
from src.tools.effect import effect_estimate
from src.tools.text import experiment_text

VERDICTS = {"trust": ("trustworthy", None), "do_not_trust": ("not_trustworthy", None),
            "cannot_tell_no_clear_difference": ("inconclusive", "no_clear_difference"),
            "cannot_tell_could_not_judge": ("inconclusive", "not_judged")}
SYSTEM = """You are shown the dashboard of an A/B test. Decide whether its headline result can be
trusted. Problems that can make a headline misleading:
- srm: the arm sizes do not match the designed split.
- logging_bug: duplicate or missing event records.
- simpson: the arms have different user mixes.
- novelty: the lift fades after a user's first exposure.
There can be none, one, or two.
Verdicts: do_not_trust if a problem is present (name every one in causes);
cannot_tell_could_not_judge if you cannot judge or a suspected problem is in doubt;
cannot_tell_no_clear_difference if nothing is wrong but the difference could be luck;
trust if nothing is wrong and the difference is clear."""
ANSWER = {"name": "baseline_verdict", "description": "Give the verdict.", "parameters": {
    "type": "object", "required": ["verdict", "causes", "why"], "properties": {
        "verdict": {"type": "string", "enum": list(VERDICTS)},
        "causes": {"type": "array", "items": {"type": "string", "enum": list(CAUSES)}},
        "why": {"type": "string"}}}}
FACTS = ("duration_days", "primary_metric", "design_split_treatment", "users")
HEADLINE = ("relative_lift", "difference", "ci_low", "ci_high", "p_value", "conclusion")


def dashboard(exp_id: str) -> tuple[dict, dict]:
    """(what the model is shown, the headline numbers). No experiment id, notes or checks."""
    facts = describe_experiment(exp_id)["numbers"]
    headline = effect_estimate(exp_id)["numbers"]
    return {"description": experiment_text(exp_id)["description"],
            **{k: facts.get(k) for k in FACTS},
            "headline": {k: headline.get(k) for k in HEADLINE}}, headline


def run_baseline(llm: OpenAILLM, exp_id: str) -> dict:
    """One verdict, in the same shape as the agent's, so one scorer reads both."""
    shown, headline = dashboard(exp_id)
    budget = new_budget()
    events, args = [], {}
    try:
        args = ask(llm, budget, SYSTEM, json.dumps(shown), [ANSWER], force=ANSWER["name"]).args
    except LLMError as e:  # recorded like the agent's, for the harness to judge
        events = [{"type": "error", "kind": e.kind}]
    word, given = args.get("verdict"), args.get("causes")
    valid = word in VERDICTS and isinstance(given, list) and all(c in CAUSES for c in given)
    # An answer outside the allowed form scores as "could not judge" and is marked.
    trust, unsure = VERDICTS[word] if valid else VERDICTS["cannot_tell_could_not_judge"]
    causes = sorted(set(given)) if valid and trust == "not_trustworthy" else []
    verdict = {"trust": trust, "cannot_tell_reason": unsure, "corrected_estimate": None,
               "labels": causes or (["genuine"] if trust == "trustworthy" else []),
               "dismissed_flags": []}
    status = "llm_error" if events else "concluded" if valid else "bad_answer"
    return {"status": status, "verdict": verdict, "budget": budget,
            "evidence": [{"result": {"numbers": headline}}], "revisions": [], "events": events,
            "shown": shown, "why": str(args.get("why", ""))[:600]}
