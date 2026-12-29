"""The startup isolation report: one log line saying what this process is allowed to do.

It tries each forbidden action once, so the line states what happened, not what was intended.
Where the system cannot say (no /proc outside Linux), the line says so instead of guessing.
"""
import logging
import os
import pwd
from pathlib import Path

import duckdb

from src.tools.common import open_readonly

log = logging.getLogger("analyst.startup")
log.setLevel(logging.INFO)  # the application's own logger: the platform's log shows this line
CODE_FOLDER = Path(__file__).resolve().parents[2]
PROBE = ".isolation_probe"


def _status_field(name: str) -> str:
    """A field of /proc/self/status, or why it cannot be read."""
    try:
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith(name + ":"):
                return line.split(":", 1)[1].strip()
    except OSError:
        return "unavailable (no /proc here)"
    return "unavailable (not listed)"


def _capabilities() -> str:
    value = _status_field("CapEff")
    return "none" if value.strip("0") == "" else value


def _can_write_code_folder() -> str:
    path = CODE_FOLDER / PROBE
    try:
        path.touch(exist_ok=False)
    except OSError:
        return "no"
    path.unlink()
    return "YES"


def _database(statement: str) -> str:
    """'blocked' if the read-only analysis connection refuses the statement."""
    try:
        with open_readonly() as con:
            con.execute(statement)
    except duckdb.Error:
        return "blocked"
    return "ALLOWED"


def report() -> dict[str, str]:
    uid = os.getuid()
    try:
        user = pwd.getpwuid(uid).pw_name
    except KeyError:
        user = "(no name)"
    return {"user": user, "uid": str(uid), "capabilities_effective": _capabilities(),
            "no_new_privs": _status_field("NoNewPrivs"),
            "code_folder_writable": _can_write_code_folder(),
            "database_writes": _database("DELETE FROM events WHERE false"),
            "database_file_access": _database("SELECT * FROM read_csv('/etc/hosts')")}


def log_report() -> None:
    log.info("startup isolation: " + " ".join(f"{k}={v}" for k, v in report().items()))
