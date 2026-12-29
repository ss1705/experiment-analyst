"""The system of record: pending reviews, approvals, published reports and past cases.

Everything here lives in Firestore, so it survives restarts and redeploys.
"""
from google.api_core.exceptions import Conflict
from google.cloud import firestore

from src import config

CASE_SCAN_LIMIT = 400  # newest past cases read per lookup; ranking happens in code


class DurableFirestoreStore:
    def __init__(self, project_id: str, prefix: str = "") -> None:
        self._client = firestore.Client(project=project_id)
        self._prefix = prefix

    def _doc(self, collection: str, run_id: str):
        return self._client.collection(self._prefix + collection).document(run_id)

    def _get(self, collection: str, run_id: str) -> dict | None:
        snapshot = self._doc(collection, run_id).get(timeout=config.STORE_TIMEOUT_S)
        return snapshot.to_dict() if snapshot.exists else None

    def _create(self, collection: str, run_id: str, data: dict) -> bool:
        """Write only if absent. Firestore guarantees that exactly one concurrent caller wins."""
        try:
            self._doc(collection, run_id).create(data, timeout=config.STORE_TIMEOUT_S)
        except Conflict:
            return False
        return True

    def save_review(self, run_id: str, review: dict) -> None:
        self._doc("pending_reviews", run_id).set(review, timeout=config.STORE_TIMEOUT_S)

    def get_review(self, run_id: str) -> dict | None:
        return self._get("pending_reviews", run_id)

    def create_approval(self, run_id: str, approval: dict) -> bool:
        return self._create("approvals", run_id, approval)

    def get_approval(self, run_id: str) -> dict | None:
        return self._get("approvals", run_id)

    def reclaim_approval(self, run_id: str, claimed_at: str) -> None:
        self._doc("approvals", run_id).update({"claimed_at": claimed_at},
                                              timeout=config.STORE_TIMEOUT_S)

    def publish(self, run_id: str, report: dict) -> bool:
        return self._create("published_reports", run_id, report)

    def get_published(self, run_id: str) -> dict | None:
        return self._get("published_reports", run_id)

    def save_case(self, run_id: str, case: dict) -> None:
        self._doc("investigations", run_id).set(case, timeout=config.STORE_TIMEOUT_S)

    def get_case(self, run_id: str) -> dict | None:
        return self._get("investigations", run_id)

    def count_start(self, day: str, limit: int) -> bool:
        """Add one to the day's count of started investigations, unless it is already at the
        limit. A transaction, so two servers or requests cannot both take the last place."""
        ref = self._doc("daily_starts", day)

        @firestore.transactional
        def take(transaction) -> bool:
            snapshot = ref.get(transaction=transaction, timeout=config.STORE_TIMEOUT_S)
            count = (snapshot.to_dict() or {}).get("count", 0) if snapshot.exists else 0
            if count >= limit:
                return False
            transaction.set(ref, {"count": count + 1})
            return True

        return take(self._client.transaction())

    def cases_for_metric(self, metric: str) -> list[dict]:
        # Newest first over all metrics (one automatic index), then filtered here.
        query = (self._client.collection(self._prefix + "investigations")
                 .order_by("created_at", direction=firestore.Query.DESCENDING).limit(CASE_SCAN_LIMIT))
        cases = (doc.to_dict() for doc in query.stream(timeout=config.STORE_TIMEOUT_S))
        return [case for case in cases if case.get("metric") == metric]
