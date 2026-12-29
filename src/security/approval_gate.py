"""Guardrail G2: nothing is published without a matching human approval record.

Approval records are created only by the decision endpoint (see src/review.py). No model-callable
tool can create one, and the pause's resume value carries no authority.
"""
import hashlib

PUBLISHABLE = ("approve", "correct")


class PublishRefused(Exception):
    """There is no approval that covers exactly this report."""


def report_hash(report: str) -> str:
    return hashlib.sha256(report.encode()).hexdigest()


def require_approval(approval: dict | None, run_id: str, report: str) -> dict:
    if not approval:
        raise PublishRefused("no approval record")
    if approval.get("run_id") != run_id:
        raise PublishRefused("approval belongs to another run")
    if approval.get("decision") not in PUBLISHABLE:
        raise PublishRefused("the decision does not allow publishing")
    if approval.get("report_sha256") != report_hash(report):
        raise PublishRefused("the approved report is not this report")
    return approval
