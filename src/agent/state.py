"""The investigation's notebook. Every field is plain JSON so it can be checkpointed."""
import operator
from typing import Annotated, TypedDict


class PlanItem(TypedDict):
    check: str  # a cause name, or "followup:<tool>" for a check added during the run
    status: str  # pending | supported | refuted | inconclusive | done
    rationale: str


class Evidence(TypedDict):
    tool: str
    options: dict
    result: dict  # numbers come from here, never from the model
    why: str


class GraphState(TypedDict, total=False):
    run_id: str
    experiment_id: str
    facts: dict  # structured experiment facts only, no free text
    note_check: dict  # what the quarantine let through: checked claims, rejections, flag; no text
    symptoms: list[str]  # fixed words describing the case, for finding similar ones
    prior_cases: list[dict]  # similar remembered cases: hints, never evidence
    approval: dict  # the stored approval record, set only when a report is published
    plan: list[PlanItem]
    evidence: list[Evidence]
    next_action: dict | None  # the check chosen to run next
    judge_note: str | None  # code's message when the judge needs a check not yet run
    judge_rejections: int  # decisions the code rules have refused
    story: dict  # the working conclusion, derived from the evidence
    revisions: list[dict]  # every change to the story or the plan, with its cause
    verdict: dict | None
    report: str
    budget: dict
    # running | concluded | no_conclusion | insufficient_data | budget_exhausted | llm_error |
    # cannot_investigate | error | awaiting_approval | published | rejected | publish_refused
    status: str
    events: Annotated[list[dict], operator.add]  # the trace, append-only
