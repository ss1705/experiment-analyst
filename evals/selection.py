"""Which experiments each batch runs. Every rule here is fixed before the freeze and uses only
the plan of an experiment (its set, kind and position), never an agent's result or the data.
"""
from typing import NamedTuple

REPEATS = 3
COMPOUND, HEALTHY_NO_EFFECT = 20, 50  # the generator's group numbers (evals/plans.py)
MASKED = (6, 7)  # the two-cause designs whose causes pull in opposite directions
# One repeated experiment of each kind: the lowest id, which the id shuffle makes a blind pick.
KINDS = ("healthy, real effect", "healthy, no effect", "srm", "simpson", "novelty",
         "logging_bug", "two causes", "two causes, one hiding the other")
# Held-out experiments that also get a wrong memory: the lowest id of each kind, and the false
# lesson planted for it.
MISLEADING = {"logging_bug": "genuine", "genuine": "simpson", "simpson": "novelty"}


class Run(NamedTuple):
    batch: str
    experiment: str
    repeat: int
    condition: str  # "off" or "on" (memory), or "baseline"


def kind(answer: dict) -> str:
    if answer["group"] == COMPOUND:
        return KINDS[7] if answer["index"] in MASKED else KINDS[6]
    if answer["labels"] != ["genuine"]:
        return answer["labels"][0]
    return KINDS[1] if answer["group"] == HEALTHY_NO_EFFECT else KINDS[0]


def _in(truth: dict, *sets: str) -> list[str]:
    return sorted(e for e, a in truth.items() if a["set"] in sets)


def repeated(truth: dict) -> dict[str, str]:
    """kind -> the experiment run three times. Healthy no-effect: a plain one, not a look-alike."""
    chosen = {}
    for name in KINDS:
        chosen[name] = next(e for e in _in(truth, "reported")
                            if kind(truth[e]) == name and truth[e]["look"] is None)
    return chosen


def practice(truth: dict) -> list[str]:
    """One practice experiment per single label."""
    firsts: dict[str, str] = {}
    for exp_id in _in(truth, "dev"):
        labels = truth[exp_id]["labels"]
        if len(labels) == 1 and truth[exp_id]["group"] != HEALTHY_NO_EFFECT:
            firsts.setdefault(labels[0], exp_id)
    return sorted(firsts.values())


def memory_experiments(truth: dict) -> list[str]:
    """Six held-out experiments: the lowest id of each label, then the lowest id left."""
    held_out, chosen, seen = _in(truth, "ablation"), [], set()
    for exp_id in held_out:
        if truth[exp_id]["labels"][0] not in seen:
            seen.add(truth[exp_id]["labels"][0])
            chosen.append(exp_id)
    return sorted(chosen + [next(e for e in held_out if e not in chosen)])


def misleading(truth: dict) -> dict[str, str]:
    """experiment -> the wrong label its extra past cases claim."""
    held_out = _in(truth, "ablation")
    return {next(e for e in held_out if truth[e]["labels"] == [label]): wrong
            for label, wrong in MISLEADING.items()}


def planned(batch: str, truth: dict) -> list[Run]:
    scored = _in(truth, "reported", "adaptive")
    if batch == "practice":
        return [Run(batch, e, 1, "off") for e in practice(truth)]
    if batch == "main":
        again = sorted(repeated(truth).values())
        return ([Run(batch, e, 1, "off") for e in scored]
                + [Run(batch, e, r, "off") for r in range(2, REPEATS + 1) for e in again])
    if batch == "memory":
        return [Run(batch, e, 1, c) for e in memory_experiments(truth) for c in ("off", "on")]
    if batch == "baseline":
        return [Run(batch, e, 1, "baseline") for e in scored]
    raise ValueError(f"unknown batch {batch}")
