"""Long-term memory in the flow: look up similar cases first, remember the outcome last."""
import logging

from src.agent import rules
from src.agent.state import GraphState
from src.memory import cases

log = logging.getLogger(__name__)


def recall_node(state: GraphState, records=None) -> dict:
    """`records` None means memory is off (command line, evaluation)."""
    seen = cases.symptoms(state["facts"], state["evidence"][0]["result"],
                          rules.others_differ(state["evidence"]))
    if records is None:
        return {"symptoms": seen, "prior_cases": [], "events": []}
    try:
        stored = records.cases_for_metric(state["facts"]["primary_metric"])
    except Exception as e:  # memory is a hint: carry on without it, and say so
        log.warning("memory read failed: %s", type(e).__name__)
        return {"symptoms": seen, "prior_cases": [],
                "events": [{"type": "memory_unavailable", "step": "read"}]}
    own = sum(r.get("exp_id") == state["experiment_id"] for r in stored)
    found = cases.similar(stored, state["facts"]["primary_metric"], seen, state["experiment_id"])
    return {"symptoms": seen, "prior_cases": found, "events": [{
        "type": "memory_read", "symptoms": seen, "stored": len(stored),
        "same_experiment_skipped": own,
        "unusable": sum(not cases.is_valid(r) for r in stored), "similar": found}]}


def remember_node(state: GraphState, records) -> dict:
    """Runs only after publication, which itself required a human approval."""
    case = cases.case_record(state, state["approval"])
    if not cases.is_valid(case):
        return {"events": [{"type": "guardrail_block", "guard": "memory_policy"}]}
    try:
        records.save_case(state["run_id"], case)
    except Exception as e:
        log.warning("memory write failed: %s", type(e).__name__)
        return {"events": [{"type": "memory_unavailable", "step": "write"}]}
    return {"events": [{"type": "memory_write", "labels": case["labels"],
                        "reviewer_decision": case["reviewer_decision"]}]}
