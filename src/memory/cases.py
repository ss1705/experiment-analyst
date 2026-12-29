"""What a remembered case may contain, and which past cases resemble a new one.

Only fixed words and numbers are stored or read back, never text from a dataset, the model or
the reviewer, so memory cannot carry instructions from one investigation into another.
"""
from datetime import datetime, timezone

from src import config
from src.agent.rules import CAUSES, LOCATED
from src.tools.common import EXP_ID_PATTERN

LABELS = (*CAUSES, "genuine")
REMEMBERED = ("approve", "correct")  # rejected investigations are not remembered
SYMPTOMS = ("headline_higher", "headline_lower", "headline_unclear", "uneven_groups",
            "unequal_design", "other_events_differ")
# Every way a located difference can be named (src/tools/other_events.py). Nothing else is stored.
PLACES = frozenset(
    [f"{by.replace('_', ' ')} {value}" for by, values in config.SEGMENTS.items() for value in values]
    + [f"days {a} to {b}" for a in range(1, config.DURATION_LIMIT_DAYS + 1)
       for b in range(a, min(a + config.MAX_SLICE_DAYS, config.DURATION_LIMIT_DAYS + 1))])
_HEADLINE = {"treatment_higher": "headline_higher", "treatment_lower": "headline_lower"}


def symptoms(facts: dict, headline: dict, others_differ: bool = False) -> list[str]:
    """What can be seen before any check the model chooses has run, as fixed words."""
    found = [_HEADLINE.get(headline["numbers"].get("conclusion"), "headline_unclear")]
    users = facts["users"]
    total, design = sum(users.values()), facts["design_split_treatment"]
    if total and abs(users["treatment"] / total - design) > config.UNEVEN_SHARE:
        found.append("uneven_groups")
    if design != 0.5:
        found.append("unequal_design")
    if others_differ:
        found.append("other_events_differ")
    return found


def case_record(state: dict, approval: dict) -> dict:
    """The memory of one investigation, after a human approved or corrected it."""
    corrected = approval["decision"] == "correct"
    users = state["facts"]["users"]
    labels = approval["labels"] if corrected else state["verdict"]["labels"]
    places = [e["result"]["numbers"]["slice"] for e in state["evidence"]
              if LOCATED[1] in e["result"]["flags"]] if "logging_bug" in labels else []
    return {
        **({"located": places[0]} if places else {}),
        "run_id": state["run_id"],
        "exp_id": state["experiment_id"],
        "metric": state["facts"]["primary_metric"],
        "symptoms": state["symptoms"],
        "labels": labels,
        "reviewer_decision": approval["decision"],
        "key_stats": {
            "headline_relative_lift": state["evidence"][0]["result"]["numbers"].get("relative_lift"),
            "observed_share_treatment": round(users["treatment"] / max(sum(users.values()), 1), 4),
        },
        "created_at": datetime.now(timezone.utc).isoformat(),
    }


def is_valid(record: dict) -> bool:
    """Stored records are checked again on the way in: the database is not trusted blindly."""
    def only(values, allowed) -> bool:
        return isinstance(values, list) and all(isinstance(v, str) and v in allowed for v in values)

    return (isinstance(record.get("exp_id"), str) and bool(EXP_ID_PATTERN.fullmatch(record["exp_id"]))
            and record.get("metric") in config.METRICS
            and record.get("reviewer_decision") in REMEMBERED
            and only(record.get("labels"), LABELS) and only(record.get("symptoms"), SYMPTOMS)
            and isinstance(record.get("created_at"), str)
            and ("located" not in record or record["located"] in PLACES))


def similar(records: list[dict], metric: str, seen: list[str], exp_id: str) -> list[dict]:
    """The valid past cases of OTHER experiments on the same metric sharing the most symptoms,
    newest first. An experiment's own earlier verdict must not steer its re-investigation."""
    matches, newest = [], {}
    for record in records:  # a newer review of an experiment replaces the older ones
        if is_valid(record) and record["created_at"] >= newest.get(record["exp_id"], record)["created_at"]:
            newest[record["exp_id"]] = record
    for record in newest.values():
        if record["metric"] != metric or record["exp_id"] == exp_id:
            continue
        shared = sorted(set(record["symptoms"]) & set(seen))
        if shared:
            matches.append((len(shared), record["created_at"], {
                "experiment": record["exp_id"], "labels": record["labels"],
                "reviewer": record["reviewer_decision"], "shared_symptoms": shared,
                **({"located": record["located"]} if "located" in record else {})}))
    matches.sort(key=lambda m: m[:2], reverse=True)
    return [m[2] for m in matches[:config.MEMORY_CASES]]
