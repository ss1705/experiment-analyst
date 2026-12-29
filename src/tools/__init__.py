"""The only tools an LLM may call. All are deterministic and read-only."""
from collections.abc import Callable
from typing import NamedTuple

from src import config
from src.tools.common import error_result
from src.tools.data import CORRECTIONS
from src.tools.describe import describe_experiment
from src.tools.effect import ADJUSTMENTS, effect_estimate
from src.tools.logging_check import logging_check
from src.tools.novelty import novelty_check
from src.tools.other_events import other_events_check, slice_check
from src.tools.segments import segment_breakdown
from src.tools.srm import srm_check


class Tool(NamedTuple):
    run: Callable[..., dict]
    description: str
    options: dict[str, tuple[str, ...]]  # optional argument -> allowed values


_METRIC = {"metric": tuple(config.METRICS)}
_BY = {"by": tuple(config.SEGMENTS)}
_DAY = tuple(str(n) for n in range(1, config.DURATION_LIMIT_DAYS + 1))
_SLICE = {**config.SEGMENTS, "from_day": _DAY, "to_day": _DAY}

TOOLS = {
    "describe_experiment": Tool(describe_experiment, "Basic facts: dates, metric, users per arm.", {}),
    "srm_check": Tool(srm_check, "Are the arm sizes consistent with the designed split?", {}),
    "effect_estimate": Tool(
        effect_estimate,
        "Treatment minus control with a confidence interval. Corrections can be combined: "
        "data=cleaned (duplicates and logging outages removed), days=later (after the first week "
        "of each user's exposure), adjust=user_mix (compare like users with like).",
        {**CORRECTIONS, "adjust": ADJUSTMENTS, **_METRIC, **_BY}),
    "segment_breakdown": Tool(
        segment_breakdown,
        "Overall versus per-segment effect and arm mix, for BOTH groupings (platform and "
        "user_tenure) at once. Can be run on cleaned data and/or later days, to look again after "
        "removing another problem.",
        {**_METRIC, **CORRECTIONS}),
    "novelty_check": Tool(
        novelty_check,
        "Does the effect fade with days since first exposure? data=cleaned looks again without "
        "duplicate records and silent hours.",
        {**_METRIC, "data": CORRECTIONS["data"]}),
    "logging_check": Tool(logging_check, "Duplicate event records and silent hours, per arm.", {}),
    "other_events_check": Tool(
        other_events_check, "Does the event type this test does not measure differ between arms?", {}),
    "slice_check": Tool(
        slice_check,
        "Is the difference in the unmeasured event type confined to one slice? Give exactly one: "
        "platform, or user_tenure, or from_day and to_day (day 1 is the start date; at most 7 days). "
        "A slice holding more than half of the users cannot be confirmed.",
        _SLICE),
}
CODE_ONLY = ("describe_experiment", "other_events_check")  # run by code, never offered to a model


def tool_schemas() -> list[dict]:
    """Function-calling schemas. Every allowed value is listed, and nothing else is accepted."""
    schemas = []
    for name, tool in TOOLS.items():
        properties = {"exp_id": {"type": "string"}}
        properties |= {k: {"type": "string", "enum": list(v)} for k, v in tool.options.items()}
        schemas.append({"type": "function", "function": {
            "name": name, "description": tool.description,
            "parameters": {"type": "object", "properties": properties, "required": ["exp_id"],
                           "additionalProperties": False}}})
    return schemas


def run_tool(name: object, args: object) -> dict:
    """Run a tool requested by a model. Name and arguments are untrusted."""
    if not isinstance(name, str) or name not in TOOLS:
        return error_result(None, "unknown_tool")  # the requested name is not echoed
    tool = TOOLS[name]
    # Only the declared arguments get through: a model can never set internals such as db_path.
    if (not isinstance(args, dict) or "exp_id" not in args
            or any(k != "exp_id" and (k not in tool.options or v not in tool.options[k])
                   for k, v in args.items())):
        return error_result(name, "invalid_argument")
    return tool.run(**args)
