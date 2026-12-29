"""Simulate one synthetic A/B experiment as column arrays. Defect injectors will live here."""
from dataclasses import dataclass
from datetime import date

import numpy as np

PLATFORMS, PLATFORM_SHARE, PLATFORM_RATE = ("ios", "android", "web"), (0.4, 0.4, 0.2), (1.2, 1.0, 0.7)
TENURES, TENURE_SHARE, TENURE_RATE = ("new", "returning"), (0.3, 0.7), (0.7, 1.15)
DAILY_RATE = {"click": 0.20, "stream": 0.60}  # events per user per day before multipliers
DURATION_DAYS = 14
ENROLL_DAYS = 7  # users join over the first week, so exposure day differs from calendar day
ACTIVITY_SHAPE = 2.0  # gamma shape: some users are far more active than others
DAY = 86_400


@dataclass(frozen=True)
class Spec:
    exp_id: str
    primary_metric: str  # "clicks_per_user" or "streams_per_user"
    primary_event: str
    start: date
    n_users: int
    design_split: float  # intended share of users in treatment
    true_effect: float  # relative lift on the primary metric, e.g. 0.2 = +20 %
    description: str
    final_counts: tuple[int, int] | None = None  # exact (control, treatment) after losing users
    biased_loss: bool = False  # True: mostly low-activity users go missing
    # (control shares, treatment shares) when the arms get different platform mixes
    platform_by_arm: tuple[tuple[float, ...], tuple[float, ...]] | None = None
    # (starting extra lift, days for it to shrink to about a third) for a novelty effect
    novelty: tuple[float, float] | None = None
    # ("duplicates", arm is treatment, share repeated) or ("gap", arm is treatment, hours lost)
    logging_bug: tuple[str, bool, float] | None = None
    # (arm is treatment, share) of all events lost at random: no gap and no repeat to see
    random_loss: tuple[bool, float] | None = None
    # (arm is treatment, share, "platform", index) or (arm, share, "days", (first, last)), day 1 first
    slice_loss: tuple[bool, float, str, object] | None = None
    # True: the effect raises both clicks and streams. A platform index: only on that platform.
    effect_on_all: bool = False
    effect_platform: int | None = None


def _assign_arms(spec: Spec, rng: np.random.Generator) -> np.ndarray:
    """Return one treatment flag per user, as assigned before any users are lost."""
    if spec.final_counts is None:
        return rng.random(spec.n_users) < spec.design_split
    control, treatment = spec.final_counts
    # The arm that ends up short started at the size the design implies.
    odds = spec.design_split / (1 - spec.design_split)
    if treatment < control * odds:
        treatment = round(control * odds)
    else:
        control = round(treatment / odds)
    return rng.permutation(np.repeat([False, True], [control, treatment]))


def _surviving_users(spec: Spec, treated: np.ndarray, activity: np.ndarray,
                     rng: np.random.Generator) -> np.ndarray:
    """Drop users from the over-assigned arm until the planned counts are met exactly."""
    keep = np.ones(treated.size, dtype=bool)
    for arm, target in zip((False, True), spec.final_counts or ()):
        members = np.flatnonzero(treated == arm)
        weight = 1 / (0.1 + activity[members]) ** 2 if spec.biased_loss else np.ones(members.size)
        lost = rng.choice(members, members.size - target, replace=False, p=weight / weight.sum())
        keep[lost] = False
    return keep


def _novelty_events(spec: Spec, base: np.ndarray, treated: np.ndarray, remaining: np.ndarray,
                    rng: np.random.Generator) -> tuple[np.ndarray, np.ndarray]:
    """Extra treatment events whose rate fades exponentially from each user's join time.

    Returns (owner index, seconds after joining) for each extra event.
    """
    boost, fade_days = spec.novelty
    seen = 1 - np.exp(-remaining / DAY / fade_days)  # share of the fading curve observed
    owner = np.repeat(np.arange(base.size), rng.poisson(base * treated * boost * fade_days * seen))
    since_join = -fade_days * np.log1p(-rng.random(owner.size) * seen[owner])
    return owner, (since_join * DAY).astype(np.int64)


def _outage(spec: Spec, in_arm: np.ndarray, second: np.ndarray,
            rng: np.random.Generator) -> np.ndarray:
    """Events that survive when one arm logs nothing for a stretch of whole hours."""
    length = int(spec.logging_bug[2])
    # After day 5, when enough users have joined for the silence to be visible.
    first = int(rng.integers(5 * 24, DURATION_DAYS * 24 - length + 1))
    hour = second // 3600
    return ~(in_arm & (hour >= first) & (hour < first + length))


def _lost(spec: Spec, treated: np.ndarray, platform: np.ndarray, second: np.ndarray,
          rng: np.random.Generator) -> np.ndarray:
    """Which events (one entry each) are never saved."""
    lost = np.zeros(second.size, dtype=bool)
    if spec.random_loss:
        arm, share = spec.random_loss
        lost |= (treated == arm) & (rng.random(second.size) < share)
    if spec.slice_loss:
        arm, share, kind, where = spec.slice_loss
        inside = (platform == where if kind == "platform"
                  else (second // DAY >= where[0] - 1) & (second // DAY < where[1]))
        lost |= (treated == arm) & inside & (rng.random(second.size) < share)
    return lost


def simulate_experiment(spec: Spec, rng: np.random.Generator) -> dict[str, dict[str, np.ndarray]]:
    """Return the `assignments` and `events` columns for one experiment."""
    treated = _assign_arms(spec, rng)
    n = treated.size
    if spec.platform_by_arm is None:
        platform = rng.choice(len(PLATFORMS), n, p=PLATFORM_SHARE)
    else:
        draws = [rng.choice(len(PLATFORMS), n, p=shares) for shares in spec.platform_by_arm]
        platform = np.where(treated, draws[1], draws[0])
    tenure = rng.choice(len(TENURES), n, p=TENURE_SHARE)
    activity = rng.gamma(ACTIVITY_SHAPE, 1 / ACTIVITY_SHAPE, n)  # mean 1
    joined = rng.integers(0, ENROLL_DAYS * DAY, n)  # seconds after the start
    keep = _surviving_users(spec, treated, activity, rng)
    treated, platform, tenure, activity, joined = (
        a[keep] for a in (treated, platform, tenure, activity, joined))
    n = treated.size  # users are numbered after the loss, so ids show no gaps
    remaining = DURATION_DAYS * DAY - joined
    start = np.datetime64(spec.start.isoformat(), "us")
    user_ids = np.array([f"u{i:05d}" for i in range(n)], dtype=object)

    owners, seconds, types = [], [], []
    for event_type, daily in DAILY_RATE.items():
        lift = spec.true_effect if event_type == spec.primary_event or spec.effect_on_all else 0.0
        base = daily * np.take(PLATFORM_RATE, platform) * np.take(TENURE_RATE, tenure) * activity
        reached = treated if spec.effect_platform is None else treated & (platform == spec.effect_platform)
        expected = base * (remaining / DAY) * (1 + lift * reached)
        owner = np.repeat(np.arange(n), rng.poisson(expected))
        # Each event falls uniformly between the user's join time and the end.
        offset = (rng.random(owner.size) * remaining[owner]).astype(np.int64)
        if spec.novelty and event_type == spec.primary_event:
            extra_owner, extra_offset = _novelty_events(spec, base, treated, remaining, rng)
            owner, offset = np.concatenate([owner, extra_owner]), np.concatenate([offset, extra_offset])
        seconds.append(joined[owner] + offset)
        owners.append(owner)
        types.append(np.full(owner.size, event_type, dtype=object))
    owner, second, kind = np.concatenate(owners), np.concatenate(seconds), np.concatenate(types)
    order = np.lexsort((owner, second))  # log order: by time
    owner, second, kind = owner[order], second[order], kind[order]
    if spec.logging_bug and spec.logging_bug[0] == "gap":
        kept = _outage(spec, treated[owner] == spec.logging_bug[1], second, rng)
        owner, second, kind = owner[kept], second[kept], kind[kept]
    if spec.random_loss or spec.slice_loss:
        kept = ~_lost(spec, treated[owner], platform[owner], second, rng)
        owner, second, kind = owner[kept], second[kept], kind[kept]
    row = np.arange(owner.size)  # which record each row is; a repeated record keeps its id
    if spec.logging_bug and spec.logging_bug[0] == "duplicates":
        _, arm, share = spec.logging_bug
        exposed = (treated[owner] == arm) & (kind == spec.primary_event)
        repeated = np.flatnonzero(exposed & (rng.random(owner.size) < share))
        row = np.sort(np.concatenate([row, repeated]))
        owner, second, kind = owner[row], second[row], kind[row]

    return {
        "assignments": {
            "exp_id": np.full(n, spec.exp_id, dtype=object),
            "user_id": user_ids,
            "arm": np.where(treated, "treatment", "control").astype(object),
            "assigned_at": start + joined.astype("timedelta64[s]"),
            "platform": np.array(PLATFORMS, dtype=object)[platform],
            "user_tenure": np.array(TENURES, dtype=object)[tenure],
        },
        "events": {
            "exp_id": np.full(owner.size, spec.exp_id, dtype=object),
            "user_id": user_ids[owner],
            "event_id": np.array([f"{spec.exp_id}-e{i:07d}" for i in row], dtype=object),
            "ts": start + second.astype("timedelta64[s]"),
            "event_type": kind,
            "value": np.ones(owner.size),
        },
    }
