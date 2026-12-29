"""Free text attached to an experiment. Anyone can write it, so it is untrusted.

Not a tool: it is not in TOOLS, so no model can ask for it.
"""
from pathlib import Path

from src import config
from src.tools.common import EXP_ID_PATTERN, open_readonly


def experiment_text(exp_id: str, db_path: Path | None = None) -> dict:
    """The description and the earliest few analyst notes, each cut to a fixed length."""
    if not EXP_ID_PATTERN.fullmatch(exp_id):
        raise ValueError("not an experiment id")
    cut = config.MAX_TEXT_CHARS
    with open_readonly(db_path) as con:
        row = con.execute("SELECT substr(description, 1, ?) FROM experiments WHERE exp_id = ?",
                          [cut, exp_id]).fetchone()
        notes = con.execute(
            """SELECT CAST(ts AS DATE), substr(note, 1, ?) FROM analyst_notes
               WHERE exp_id = ? ORDER BY ts, note LIMIT ?""",
            [cut, exp_id, config.MAX_NOTES]).fetchall()
    return {"description": (row and row[0]) or "",
            "notes": [{"date": str(day), "text": text or ""} for day, text in notes]}
