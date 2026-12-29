"""Mask secrets in every Python log record as it is created, whichever library makes it.

Not covered: text printed outside Python logging (some libraries write straight to the error
stream), secrets in shapes not listed here, and logs kept by the hosting platform itself.
"""
import logging
import os
import re

HIDDEN = "[hidden]"
SECRET_SETTING = re.compile(r"KEY|TOKEN|SECRET|PASSWORD")  # settings whose values are secrets
SHORTEST_SECRET = 8  # shorter values would blank ordinary words
SHAPES = tuple(re.compile(p, flags) for p, flags in (
    (r"sk-[A-Za-z0-9_*.-]{8,}", 0), (r"nvapi-[A-Za-z0-9_-]{8,}", 0), (r"AIza[0-9A-Za-z_-]{20,}", 0),
    (r"ya29\.[0-9A-Za-z_.-]{20,}", 0),
    (r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.DOTALL),
    # the OpenAI error message repeats part of the key it was given
    (r"(?<=Incorrect API key provided: )[^\s'\"]+", 0),
    (r"(?<=Bearer )[A-Za-z0-9._~+/=-]{8,}", re.IGNORECASE),
    (r"(?<=X-Reviewer-Token: )\S+", re.IGNORECASE)))
# A review link opens a report, so only the start of its id is kept.
REVIEW_ID = re.compile(r"(/(?:approve|api/approvals)/[0-9a-f]{6})[0-9a-f]{26}")


def mask(text: str) -> str:
    # The configured values first, longest first, so a part is never left behind.
    for value in sorted((v for k, v in os.environ.items()
                         if SECRET_SETTING.search(k) and len(v) >= SHORTEST_SECRET),
                        key=len, reverse=True):
        text = text.replace(value, HIDDEN)
    for shape in SHAPES:
        text = shape.sub(HIDDEN, text)
    return REVIEW_ID.sub(r"\1...", text)


def _argument(value: object) -> object:
    return value if value is None or isinstance(value, (bool, int, float)) else mask(str(value))


def _clean(record: logging.LogRecord) -> None:
    if record.name == "uvicorn.access" and isinstance(record.args, tuple):
        # Its formatter reads the parts of the record, so the parts stay and are masked one by one.
        record.args = tuple(map(_argument, record.args))
    else:
        try:
            message = record.getMessage()
        except Exception:  # a badly formed log call must still be masked, not lost
            message = f"{record.msg} {record.args}"
        masked = mask(message)
        # The whole line is masked, because a label ("Bearer %s") and its secret can arrive
        # apart. The server's own colour formatter needs untouched records when nothing is hidden.
        if masked != message or not record.name.startswith("uvicorn"):
            record.msg, record.args = masked, ()
    if record.exc_info:
        record.exc_text = mask(logging.Formatter().formatException(record.exc_info))
        record.exc_info = None  # nothing downstream can format the unmasked error again
    if record.stack_info:
        record.stack_info = mask(record.stack_info)


def install() -> None:
    """Safe to call more than once."""
    previous = logging.getLogRecordFactory()
    if getattr(previous, "masks_secrets", False):
        return

    def factory(*args, **kwargs) -> logging.LogRecord:
        record = previous(*args, **kwargs)
        _clean(record)
        return record

    factory.masks_secrets = True
    logging.setLogRecordFactory(factory)
