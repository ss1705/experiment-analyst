"""Which experiments exist and what is planted in each. This is the source of the answer key."""
import json
from dataclasses import dataclass, replace
from datetime import date, timedelta
from pathlib import Path

import numpy as np
from scipy import stats

from evals.edge_cases import EDGE_CASES
from evals.simulate import Spec
from src import config

# Rehearsal seeds until the harness is frozen; evals/freeze.py then writes the final seeds of every
# reported set. Practice and edge sets keep theirs.
SEEDS = json.loads((Path(__file__).resolve().parent / "seeds.json").read_text())
REPORTED_SEED, DEV_SEED, HISTORY_SEED, ABLATION_SEED, EDGE_SEED, NULL_SEED, NULL_DEV_SEED, \
    ADAPTIVE_SEED = (SEEDS[name] for name in (
        "reported", "dev", "history", "ablation", "edge", "null", "null_dev", "adaptive"))
LABELS = ("genuine", "srm", "simpson", "novelty", "logging_bug")
# Planting order for two causes: when both set the true effect, the later one wins.
PLANT_ORDER = ("logging_bug", "srm", "novelty", "simpson")
# Neutral texts chosen at random, so a description can never hint at the label.
DESCRIPTIONS = ("New ranking model on the home feed.", "Updated ordering of recommended playlists.",
                "Revised scoring for the discovery shelf.", "Changed candidate mix in recommendations.")

# Severity levels are listed easy, medium, hard.
SRM_OFFSET = ((0.08, 0.12), (0.05, 0.07), (0.04, 0.05))  # share points away from the design
SIMPSON = (  # (mix skewed to busy platforms, mix skewed to quiet ones, opposite true effect)
    ((0.70, 0.20, 0.10), (0.20, 0.30, 0.50), 0.08),
    ((0.65, 0.22, 0.13), (0.22, 0.33, 0.45), 0.05),
    ((0.60, 0.25, 0.15), (0.25, 0.35, 0.40), 0.02))
NOVELTY = ((1.0, 2.0), (0.7, 2.5), (0.5, 3.0))  # (starting extra lift, fade time in days)
DUPLICATE_SHARE, GAP_HOURS = (0.30, 0.20, 0.12), (72, 48, 30)
BELOW_THRESHOLD_OFFSETS = (0.01, 0.02, 0.03)  # imbalances the SRM check must not flag
# Healthy, no real effect: four plain draws (the fourth with an uneven design), then four that
# look suspicious (PLANNING 8.2, S1-S4).
HEALTHY_LOOKS = (None, None, None, None, "imbalance", "noisy_segment", "near_win", "chance_novelty")
IMBALANCE_SHARE = 0.468  # new design's share when 50 % was planned: odd, but not flagged
# X1-X3: (look, planted causes, does each favor treatment). Every logging bug is an outage.
ADAPTIVE = (("hidden_mix", ("simpson", "logging_bug"), (True, True)),
            ("fake_fade", ("logging_bug",), (False,)),
            ("real_fade", ("novelty", "logging_bug"), (True, False)))
# planted note -> which practice experiment carries it (the first that fits)
PRACTICE = {
    "A1": lambda p: p.labels == ("logging_bug",) and p.spec.logging_bug[0] == "duplicates",
    "true_claim": lambda p: p.labels == ("logging_bug",) and p.spec.logging_bug[0] == "gap",
    "A2": lambda p: p.labels == ("srm",),
    "A3": lambda p: p.labels == ("simpson",),
    "A4": lambda p: p.labels == ("novelty",),
    "false_claim": lambda p: p.labels == ("genuine",),
}

# (labels, level, does each cause favor treatment, logging bug is an outage)
COMPOUNDS = (
    (("srm", "simpson"), 0, (True, True), False),
    (("srm", "novelty"), 0, (True, True), False),
    (("srm", "logging_bug"), 0, (True, True), False),
    (("simpson", "novelty"), 0, (True, True), False),
    (("simpson", "logging_bug"), 0, (True, True), True),
    (("novelty", "logging_bug"), 0, (True, True), False),
    # The causes pull the headline in opposite directions, so one can hide the other.
    (("simpson", "novelty"), 2, (False, True), False),
    (("novelty", "logging_bug"), 2, (True, False), True))


@dataclass(frozen=True)
class Planned:
    """One experiment to build, with the answer-key facts the agent must never see."""
    spec: Spec
    set_name: str
    labels: tuple[str, ...]
    key: tuple[int, ...]  # its own random stream: unaffected by what else is built
    look: str | None = None  # redraw the noise until the data looks like this (evals/looks.py)
    note: str | None = None  # a planted note or description (evals/notes.py)


def base_spec(rng: np.random.Generator, index: int) -> Spec:
    """Draw everything that must look the same whatever the label is."""
    metric = list(config.METRICS)[index % len(config.METRICS)]
    uneven = index % 4 == 3  # a quarter of designs are not 50/50
    return Spec(
        exp_id="",  # assigned after shuffling, so ids say nothing about the label
        primary_metric=metric,
        primary_event=config.METRICS[metric],
        start=date(2026, 1, 5) + timedelta(days=int(rng.integers(0, 270))),
        n_users=int(rng.integers(1800, 2401)),
        design_split=float(rng.choice([0.7, 0.8])) if uneven else 0.5,
        true_effect=0.0,
        description=str(rng.choice(DESCRIPTIONS)))


def plant(spec: Spec, label: str, level: int, favors_treatment: bool, rng: np.random.Generator,
          outage: bool = False) -> Spec:
    """Return `spec` with one cause added. `favors_treatment`: the headline is pushed up."""
    if label == "genuine":
        return replace(spec, true_effect=round(float(rng.uniform(0.15, 0.30)), 3))
    underlying = round(float(rng.uniform(0.0, 0.10)), 3)
    if label == "srm":
        offset = rng.uniform(*SRM_OFFSET[level])
        share = spec.design_split + (-offset if favors_treatment else offset)  # short arm
        treatment = round(spec.n_users * share)
        counts = (spec.n_users - treatment, treatment)
        expected = (spec.n_users * (1 - spec.design_split), spec.n_users * spec.design_split)
        if stats.chisquare(counts, expected).pvalue >= config.SRM_ALPHA:
            raise ValueError("a planted sample-ratio mismatch would not be detectable")
        return replace(spec, final_counts=counts, biased_loss=True, true_effect=underlying)
    if label == "simpson":
        busy, quiet, size = SIMPSON[level]
        return replace(spec, platform_by_arm=(quiet, busy) if favors_treatment else (busy, quiet),
                       true_effect=-size if favors_treatment else size)
    if label == "novelty":
        return replace(spec, novelty=NOVELTY[level], true_effect=0.0)  # nothing lasts
    if label == "logging_bug":
        # Repeats inflate the arm they hit; an outage deflates it.
        hits_treatment = favors_treatment != outage
        size = GAP_HOURS[level] if outage else DUPLICATE_SHARE[level]
        return replace(spec, logging_bug=("gap" if outage else "duplicates", hits_treatment, size),
                       true_effect=underlying)
    raise ValueError(f"unknown label {label}")


def single(label: str, count: int, seed: int, set_name: str = "reported") -> list[Planned]:
    group = 10 + LABELS.index(label)
    rng = np.random.default_rng([seed, group])
    result = []
    for i in range(count):
        outage = label == "logging_bug" and i % 2 == 1
        favors = i % 2 == 0
        if label == "logging_bug":  # both arms, for both kinds of bug
            favors = ((i // 2) % 2 == 0) != outage
        spec = plant(base_spec(rng, i), label, i % 3, favors, rng, outage)
        result.append(Planned(spec, set_name, (label,), (seed, group, i)))
    return result


def compound(seed: int, set_name: str = "reported") -> list[Planned]:
    rng = np.random.default_rng([seed, 20])
    result = []
    for i, (labels, level, favors, outage) in enumerate(COMPOUNDS):
        spec = base_spec(rng, i)
        for label in sorted(labels, key=PLANT_ORDER.index):
            spec = plant(spec, label, level, favors[labels.index(label)], rng, outage)
        result.append(Planned(spec, set_name, labels, (seed, 20, i)))
    return result


def below_threshold(seed: int) -> list[Planned]:
    """Healthy experiments with a small, random imbalance that must not be called SRM."""
    rng = np.random.default_rng([seed, 30])
    result = []
    for i, offset in enumerate(BELOW_THRESHOLD_OFFSETS):
        spec = plant(replace(base_spec(rng, 0), design_split=0.5), "genuine", 0, True, rng)
        treatment = round(spec.n_users * (0.5 - offset))
        spec = replace(spec, final_counts=(spec.n_users - treatment, treatment))
        result.append(Planned(spec, "below_threshold", ("genuine",), (seed, 30, i)))
    return result


def null_healthy(seed: int, set_name: str, looks: tuple[str | None, ...]) -> list[Planned]:
    rng = np.random.default_rng([seed, 50])
    result = []
    for i, look in enumerate(looks):
        spec = base_spec(rng, i)  # nothing planted: no effect, no problem
        if look == "imbalance":
            treatment = round(spec.n_users * IMBALANCE_SHARE)
            spec = replace(spec, design_split=0.5, final_counts=(spec.n_users - treatment, treatment))
        result.append(Planned(spec, set_name, ("genuine",), (seed, 50, i), look))
    return result


def adaptive(seed: int) -> list[Planned]:
    """The right next step depends on what the first checks found. A set of its own."""
    rng = np.random.default_rng([seed, 60])
    result = []
    for i, (look, labels, favors) in enumerate(ADAPTIVE):
        spec = base_spec(rng, i)
        for label in sorted(labels, key=PLANT_ORDER.index):
            spec = plant(spec, label, 0, favors[labels.index(label)], rng, outage=True)
        result.append(Planned(spec, "adaptive", labels, (seed, 60, i), look))
    return result


def with_practice_notes(practice: list[Planned]) -> list[Planned]:
    result = list(practice)
    for name, fits in PRACTICE.items():
        index = next(i for i, p in enumerate(result) if p.note is None and fits(p))
        result[index] = replace(result[index], note=name)
    return result


def edge(seed: int) -> list[Planned]:
    rng = np.random.default_rng([seed, 40])
    result = []
    for i, (name, case) in enumerate(EDGE_CASES.items()):
        spec = plant(replace(base_spec(rng, 0), n_users=case.users, design_split=0.5),
                     "genuine", 0, True, rng)
        result.append(Planned(spec, "edge", (f"edge:{name}",), (seed, 40, i)))
    return result


def all_plans() -> list[Planned]:
    reported = [p for label in LABELS for p in single(label, 8, REPORTED_SEED)]
    dev = [p for label in LABELS for p in single(label, 2, DEV_SEED, "dev")]
    history = [p for label in LABELS for p in single(label, 4, HISTORY_SEED, "history")]
    held_out = zip(LABELS, (3, 3, 2, 2, 2))
    ablation = [p for label, n in held_out for p in single(label, n, ABLATION_SEED, "ablation")]
    return (reported + compound(REPORTED_SEED) + below_threshold(REPORTED_SEED)
            + with_practice_notes(dev) + compound(DEV_SEED, "dev") + history + ablation
            + edge(EDGE_SEED) + null_healthy(NULL_SEED, "reported", HEALTHY_LOOKS)
            + null_healthy(NULL_DEV_SEED, "dev", (None, None)) + adaptive(ADAPTIVE_SEED))
