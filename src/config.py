"""Paths and statistical thresholds, in one place so reports can cite them."""
from pathlib import Path

DB_PATH = Path(__file__).resolve().parents[1] / "data" / "experiments.duckdb"

# Significance level for effects, trends and segment tests.
ALPHA = 0.05
# Stricter for sample-ratio mismatch: a false alarm would discard a healthy experiment.
SRM_ALPHA = 0.001
# Second Simpson trigger: a very clear mix difference that accounts for most of the headline.
STRONG_MIX_ALPHA = 0.001
MIX_EXPLAINS_SHARE = 0.5
# The unmeasured event type: stricter, because it is looked at in every investigation.
OTHER_ALPHA = 0.01
# Located: elsewhere the relative difference must also be small beside the one inside the slice.
ELSEWHERE_SHARE = 0.25
MAX_SLICE_SHARE = 0.5  # a slice holds at most this share of the users (or of the days)
MAX_SLICE_DAYS = 7  # a longer stretch would be most of the experiment, not a slice
DURATION_LIMIT_DAYS = 14  # day numbers a slice may name
# Below this many users in an arm a tool says "insufficient_data" instead of guessing.
MIN_USERS_PER_ARM = 30

# Primary metric name -> the event type counted per assigned user.
METRICS = {"clicks_per_user": "click", "streams_per_user": "stream"}

# Ways to split users, and the only segment names a tool will pass on.
SEGMENTS = {"platform": ("ios", "android", "web"), "user_tenure": ("new", "returning")}

# Novelty: the trend is measured over each user's first week; "steady state" starts after it.
NOVELTY_WINDOW_DAYS = 7
STEADY_STATE_FROM_DAY = 7

# A silent stretch in one arm counts as missing logging only if chance would almost never cause it.
GAP_CHANCE = 1e-5
# The first day is skipped when looking for silence in both arms: few users have joined yet.
QUIET_START_HOURS = 24

# Human approval and long-term memory.
APPROVAL_TTL_HOURS = 24
RETRY_AFTER_S = 120  # a decision still unfinished after this long may be retried
STORE_TIMEOUT_S = 10
MEMORY_CASES = 3  # similar past cases shown to the planner
UNEVEN_SHARE = 0.03  # observed vs designed share that counts as an "uneven groups" symptom

# Free text read from an experiment: how many analyst notes, and the length kept of each text.
MAX_NOTES = 5
MAX_TEXT_CHARS = 2000

# Limits on the web API (src/security/limits.py), each replaceable by a setting:
# runs at once, starts per window, starts per day, wrong passwords answered per window.
LIMIT_DEFAULTS = (2, 10, 50, 10)
LIMIT_WINDOW_S = 600
LIMIT_GRACE_S = 60  # added to the run deadline before an unreturned place is freed
# A decision with a 1,000-character note in any script fits well inside this.
MAX_BODY_BYTES = 8192
BODY_TIMEOUT_S = 10  # the whole request body must arrive within this

# Per-investigation limits for the agent.
MAX_CHECKS = 10
MAX_LLM_CALLS = 20
MAX_TOKENS = 200_000
DEADLINE_S = 240
MAX_REJECTIONS = 2  # times a disallowed answer is sent back before giving up
