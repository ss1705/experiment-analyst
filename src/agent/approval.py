"""Human-in-the-loop: save the report for review, pause, then publish only what was approved.

`records` is the durable store. Do not rename it to `store`: LangGraph overwrites a node
parameter of that name with its own (here empty) value.
"""
from datetime import datetime, timedelta, timezone

from langgraph.types import interrupt

from src import config
from src.agent import explain, rules, trace_view
from src.agent.report import facts_block
from src.agent.state import GraphState
from src.security import claim_check
from src.security.approval_gate import PublishRefused, report_hash, require_approval
from src.security.quarantine import for_review


def checked_views(report: str, evidence: list[dict]) -> list[dict]:
    """Each check as the reviewer sees it. The model's stated reason passes the number check against
    what code wrote about the checks, or is replaced by a notice."""
    views = [explain.check_view(n, e) for n, e in enumerate(evidence)]
    facts = "\n".join([report, *(line for v in views for line in (v["key"], *v["figures"]))])
    for view in views:
        if claim_check.check(view["why"], facts)[1]:
            view["why"] = "removed by the number check, because it used a number that is not in the facts."
    return views


def submit_review_node(state: GraphState, records, base_url: str) -> dict:
    """Write what the reviewer will see. Separate from the pause, which re-runs on resume."""
    now = datetime.now(timezone.utc)
    records.save_review(state["run_id"], {
        "run_id": state["run_id"], "experiment_id": state["experiment_id"],
        "report": state["report"], "report_sha256": report_hash(state["report"]),
        "verdict": state["verdict"],
        "summary": {"result": explain.verdict_title(state["verdict"]),
                    "headline": explain.headline(state["evidence"]),
                    "reasons": explain.reasons(state["verdict"], state["evidence"]),
                    "banner": explain.banner(state["verdict"], state["evidence"]),
                    "numbers": explain.numbers(state["verdict"], state["evidence"]),
                    "next_step": explain.next_step(state["verdict"])},
        "checks": checked_views(facts_block(state), state["evidence"]),
        "notes": for_review(state),  # raw text: for the reviewer's eyes only, never published
        "steps": trace_view.steps(state.get("events", [])),
        "effort": trace_view.effort(state["budget"], len(state["evidence"])),
        "created_at": now.isoformat(),
        "expires_at": (now + timedelta(hours=config.APPROVAL_TTL_HOURS)).isoformat()})
    return {"status": "awaiting_approval", "events": [
        {"type": "paused", "review_url": f"{base_url}/approve/{state['run_id']}"}]}


def approval_interrupt(state: GraphState) -> dict:
    """Pause here. LangGraph re-runs this whole function on resume, so it does nothing else.

    The resume value is deliberately ignored: authority comes from the stored approval record.
    """
    interrupt({"run_id": state["run_id"]})
    return {"events": [{"type": "resumed"}]}


def reviewer_result(approval: dict, agent_verdict: dict) -> dict:
    """What a corrected report says on top: the reviewer's call, decided by the ladder's rule."""
    verdict = rules.reviewer_verdict(approval["labels"])
    return {
        "result": f"{explain.verdict_title(verdict)} (reviewer's decision)",
        "trust": verdict["trust"],
        "findings": ", ".join(explain.CAUSE_NAMES[label].lower() for label in approval["labels"]),
        "next_step": explain.next_step(verdict),
        "agent_result": explain.verdict_title(agent_verdict),
        "note": " ".join(approval["note"].split())}  # one line: a note cannot add headings


def _corrected_report(experiment_id: str, review: dict, agent_report: str) -> str:
    return "\n".join((
        f"{experiment_id} - RESULT: {review['result']}",
        "This result is the reviewer's call and replaces the agent's.",
        f"Findings: {review['findings']}",
        *([f"Reviewer note: {review['note']}"] if review["note"] else []),
        f"Next step: {review['next_step']}",
        "", "--- The agent's report, before the correction ---", agent_report))


def publish_node(state: GraphState, records) -> dict:
    """Errors are not caught here: a failed publish leaves the run waiting at this step."""
    approval = records.get_approval(state["run_id"])
    if approval and approval.get("decision") == "reject":
        return {"status": "rejected", "events": [{"type": "rejected"}]}
    try:
        approval = require_approval(approval, state["run_id"], state["report"])
    except PublishRefused as e:
        return {"status": "publish_refused", "events": [
            {"type": "guardrail_block", "guard": "publish_gate", "reason": str(e)}]}
    review = (reviewer_result(approval, state["verdict"])
              if approval["decision"] == "correct" else None)
    text = (_corrected_report(state["experiment_id"], review, state["report"])
            if review else state["report"])
    records.publish(state["run_id"], {  # create-only, so a retry cannot publish twice
        "run_id": state["run_id"], "experiment_id": state["experiment_id"],
        "report": text, "reviewer": review,
        "decision": approval["decision"], "decided_at": approval["decided_at"],
        "published_at": datetime.now(timezone.utc).isoformat()})
    return {"status": "published", "approval": approval, "events": [
        {"type": "approved", "decision": approval["decision"]}, {"type": "published"}]}
