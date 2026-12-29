"""Shared plumbing for the analysis tools: read-only access and one result shape."""
import logging
import math
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from functools import wraps
from pathlib import Path
from typing import Any

import duckdb

from src import config

log = logging.getLogger(__name__)
EXP_ID_PATTERN = re.compile(r"exp_[0-9]{4}")  # not \d, which also matches non-ASCII digits

# Fixed texts only: exception messages can carry paths or data and are never returned.
ERROR_MESSAGES = {
    "invalid_id": "The experiment id is not in the expected format.",
    "not_found": "No experiment with that id exists.",
    "invalid_argument": "A tool argument is not one of the allowed values.",
    "unknown_tool": "No such tool exists.",
    "internal": "The analysis tool failed.",
}


class ToolError(Exception):
    """A failure the caller can be told about, identified by an ERROR_MESSAGES key."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class InsufficientData(Exception):
    """The data cannot support a statistic; `reason` is a fixed text written by the tool."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def error_result(tool: str | None, code: str, exp_id: str | None = None) -> dict:
    """The result envelope for a failure, with a fixed message."""
    return {"tool": tool, "exp_id": exp_id, "status": "error", "flags": [], "numbers": {},
            "error": {"type": code, "message": ERROR_MESSAGES[code]}}


@contextmanager
def open_readonly(path: Path | None = None) -> Iterator[duckdb.DuckDBPyConnection]:
    """Open the analysis database with writes and all file/network access disabled."""
    con = duckdb.connect(str(path or config.DB_PATH), read_only=True,
                         config={"enable_external_access": False})
    try:
        yield con
    finally:
        con.close()


def json_safe(value: Any) -> Any:
    """Convert to plain JSON types. A NaN or infinity means the statistic is undefined."""
    if isinstance(value, dict):
        return {str(k): json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(v) for v in value]
    if hasattr(value, "item"):  # NumPy scalar
        value = value.item()
    if isinstance(value, float) and not math.isfinite(value):
        raise InsufficientData("a statistic is undefined for this data")
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    return str(value)  # dates


def analysis_tool(name: str) -> Callable:
    """Wrap `fn(con, exp_id, **args) -> (flags, numbers)` into the common result envelope."""

    def decorate(fn: Callable) -> Callable:
        @wraps(fn)
        def run(exp_id: str, db_path: Path | None = None, **args: Any) -> dict:
            result = {"tool": name, "exp_id": None, "status": "ok",
                      "flags": [], "numbers": {}, "error": None}
            try:
                if not isinstance(exp_id, str) or not EXP_ID_PATTERN.fullmatch(exp_id):
                    raise ToolError("invalid_id")
                result["exp_id"] = exp_id  # echoed only once it is known to be harmless
                with open_readonly(db_path) as con:
                    records = con.execute("SELECT COUNT(*) FROM experiments WHERE exp_id = ?",
                                          [exp_id]).fetchone()[0]
                    if not records:
                        raise ToolError("not_found")
                    if records > 1:
                        raise InsufficientData("more than one record exists for this experiment")
                    flags, numbers = fn(con, exp_id, **args)
                result["flags"], result["numbers"] = json_safe(flags), json_safe(numbers)
            except InsufficientData as e:
                result["status"] = "insufficient_data"
                result["numbers"] = {"reason": e.reason}
            except ToolError as e:
                return error_result(name, e.code, result["exp_id"])
            except Exception as e:  # boundary: a tool must never crash the agent run
                log.error("tool %s failed: %s", name, type(e).__name__)
                return error_result(name, "internal", result["exp_id"])
            return result

        return run

    return decorate
