"""The experiments of the record-loss tests (evaluation_report.md 2.7): kinds of damage and of real effect
that move the unmeasured events, beside healthy and single-problem experiments. Seeds are given by
the caller, so development and decision data never share one."""
from dataclasses import replace

import numpy as np

from evals.plans import LABELS, Planned, base_spec, compound, plant, single

LOSS_SHARE, SLICE_SHARE = 0.30, 0.70
DAY_STRETCHES = ((6, 8), (9, 12), (5, 7), (11, 13))


def _healthy(rng: np.random.Generator, index: int, real: bool):
    spec = base_spec(rng, index)
    return plant(spec, "genuine", 0, True, rng) if real else spec


def _build(seed: int, group: int, name: str, count: int, labels: tuple[str, ...], change) -> list[Planned]:
    rng = np.random.default_rng([seed, group])
    result = []
    for i in range(count):
        result.append(Planned(change(rng, i), name, labels, (seed, group, i)))
    return result


def record_loss_plans(seed: int) -> list[Planned]:
    def random_loss(hits_treatment: bool):
        return lambda rng, i: replace(_healthy(rng, i, False), random_loss=(hits_treatment, LOSS_SHARE))

    def slice_loss(rng, i):  # four lose one platform, four lose a few days; both arms take turns
        hits = i % 2 == 0
        if i < 4:
            return replace(_healthy(rng, i, False), slice_loss=(hits, SLICE_SHARE, "platform", i // 2))
        return replace(_healthy(rng, i, False), slice_loss=(hits, SLICE_SHARE, "days", DAY_STRETCHES[i - 4]))

    def both(platform_only: bool):
        def change(rng, i):
            return replace(_healthy(rng, i, True), effect_on_all=True,
                           effect_platform=i % 2 if platform_only else None)
        return change

    healthy = ("genuine",)
    return (_build(seed, 71, "t1", 16, healthy, random_loss(True))
            + _build(seed, 72, "t2", 8, healthy, random_loss(False))
            + _build(seed, 73, "t3", 8, ("logging_bug",), slice_loss)
            + _build(seed, 74, "t4", 32, healthy, lambda rng, i: _healthy(rng, i, i % 2 == 0))
            + _build(seed, 75, "t5", 8, healthy, both(False))
            + _build(seed, 76, "t5b", 4, healthy, both(True))
            + [p for label in LABELS if label != "genuine" for p in single(label, 8, seed, "t6")]
            + compound(seed, "t6"))


# Which seed makes which set's data in the reported counts.
TEST_SEEDS = {"t1": 1, "t2": 2, "t3": 3, "t4": 4, "t5": 5, "t5b": 5, "t6": 6}
DECISION_BASE, REPEAT_BASE = 910000, 910010


def decision_plans(base: int) -> list[Planned]:
    return [p for name, offset in TEST_SEEDS.items()
            for p in record_loss_plans(base + offset) if p.set_name == name]
