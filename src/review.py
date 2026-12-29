"""What happens when a reviewer opens a report and decides on it."""
import logging
from datetime import datetime, timezone

from langgraph.types import Command

from src import config
from src.agent.graph import run_config
from src.security.validation import Decision

log = logging.getLogger(__name__)
WAITING_STEPS = ("human_approval", "publish", "write_memory")


class ReviewError(Exception):
    """A refusal with an HTTP status and a fixed message that is safe to show."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status, self.message = status, message


def _expired(review: dict) -> bool:
    return datetime.now(timezone.utc) > datetime.fromisoformat(review["expires_at"])


def _memory_state(store, run_id: str) -> str:
    """Whether the published case really is in memory, read from the store itself so that a
    failed write stays visible after a reload."""
    try:
        return "saved" if store.get_case(run_id) else "not_saved"
    except Exception as e:
        log.warning("memory check failed: %s", type(e).__name__)
        return "unknown"


def view(store, run_id: str) -> dict:
    review = store.get_review(run_id)
    if not review:
        raise ReviewError(404, "No report is waiting under that id.")
    approval, published = store.get_approval(run_id), store.get_published(run_id)
    if published:
        status = "published"
    elif approval:
        status = "rejected" if approval["decision"] == "reject" else "processing"
    else:
        status = "expired" if _expired(review) else "pending"
    return {**review, "status": status, "published_report": (published or {}).get("report"),
            "reviewer": (published or {}).get("reviewer"),
            "memory": _memory_state(store, run_id) if published else None}


def decide(graph, store, run_id: str, body: Decision) -> dict:
    """Record the decision, then let the paused run act on it. Every refusal comes before
    the run is touched: a bad request must never consume the pause."""
    review = store.get_review(run_id)
    if not review:
        raise ReviewError(404, "No report is waiting under that id.")
    existing = store.get_approval(run_id)
    if not existing and _expired(review):
        raise ReviewError(410, "This report expired without a decision. Nothing was published.")
    if body.report_sha256 != review["report_sha256"]:
        raise ReviewError(409, "The report you reviewed is not the current one. Reload the page.")
    cfg = run_config(run_id)
    snapshot = graph.get_state(cfg)
    # Resuming a run that is not paused would silently start a new one.
    if not snapshot.next or snapshot.next[0] not in WAITING_STEPS or (
            snapshot.next[0] == "human_approval" and not any(t.interrupts for t in snapshot.tasks)):
        raise ReviewError(409, "This investigation is not waiting for a decision.")

    now = datetime.now(timezone.utc)
    if existing is None:
        record = {"run_id": run_id, **body.model_dump(), "decided_at": now.isoformat(),
                  "claimed_at": now.isoformat()}
        if not store.create_approval(run_id, record):
            raise ReviewError(409, "A decision for this report is already being processed.")
    else:  # an earlier attempt was recorded but did not finish
        if existing["decision"] != body.decision:
            raise ReviewError(409, "A different decision was already recorded.")
        if (now - datetime.fromisoformat(existing["claimed_at"])).total_seconds() < config.RETRY_AFTER_S:
            raise ReviewError(409, "A decision for this report is already being processed.")
        store.reclaim_approval(run_id, now.isoformat())

    try:
        paused = snapshot.next[0] == "human_approval"
        final = graph.invoke(Command(resume={"run_id": run_id}) if paused else None, cfg)
    except Exception as e:
        log.error("resume failed: %s", type(e).__name__)
        raise ReviewError(503, "Your decision was saved, but finishing it failed. "
                               "Send the same decision again in two minutes.") from None
    return {"run_id": run_id, "status": final["status"],
            "memory_saved": any(e["type"] == "memory_write" for e in final["events"])}
