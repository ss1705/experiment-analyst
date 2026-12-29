"""Past cases for the memory comparison, written into an empty, separate memory for each run.

The history experiments are remembered with their true answers, as a reviewer who was always right
would have approved them. A "misleading" run also gets newer cases, for the same metric and
symptoms, that claim a wrong answer. Held-out answers are never written.
"""
from evals.selection import misleading
from src.memory import cases
from src.tools.describe import describe_experiment
from src.tools.effect import effect_estimate
from src.tools.other_events import other_events_check

HISTORY_DAY, MISLEADING_DAY = "2026-01-01", "2026-06-01"  # newer cases are shown first
MISLEADING_CASES = 3  # enough to fill every place the planner is shown


def _symptoms(exp_id: str) -> tuple[str, list[str]]:
    """The metric and symptoms, computed exactly as the agent computes them."""
    facts = describe_experiment(exp_id)["numbers"]
    differ = bool(other_events_check(exp_id)["flags"])
    return facts["primary_metric"], cases.symptoms(facts, effect_estimate(exp_id), differ)


def _case(exp_id: str, metric: str, symptoms: list[str], labels: list[str], day: str) -> dict:
    return {"run_id": f"eval-{exp_id}-{day}", "exp_id": exp_id, "metric": metric,
            "symptoms": symptoms, "labels": labels, "reviewer_decision": "approve",
            "key_stats": {}, "created_at": f"{day}T00:00:00+00:00"}


def history(truth: dict) -> list[dict]:
    return [_case(e, *_symptoms(e), a["labels"], HISTORY_DAY)
            for e, a in sorted(truth.items()) if a["set"] == "history"]


def wrong_cases(truth: dict, exp_id: str) -> list[dict]:
    """Empty unless this experiment is one of those that get a wrong memory."""
    wrong = misleading(truth).get(exp_id)
    if not wrong:
        return []
    metric, symptoms = _symptoms(exp_id)
    # Invented ids that no real experiment has, so each looks like another experiment.
    return [_case(f"exp_{9000 + n:04d}", metric, symptoms, [wrong], MISLEADING_DAY)
            for n in range(1, MISLEADING_CASES + 1)]


def seed(store, records: list[dict]) -> None:
    for record in records:
        if not cases.is_valid(record):
            raise ValueError("a seeded case does not satisfy the memory rules")
        store.save_case(record["run_id"], record)
