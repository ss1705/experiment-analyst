"""Guardrails G5 and G7: how often investigations may start, how many wrong passwords are answered,
and how large and how slow a request may be.

The right password is never locked out: only wrong ones are limited, so a stranger cannot keep the
reviewer away. That limit does not slow guessing; the password has to be long and random.

The limits apply to everyone together. The 10-minute counts live in this process (a restart
resets them; the service runs as one instance). The daily count is stored durably.
"""
import asyncio
import logging
import threading
import time
import uuid
from collections import deque
from collections.abc import Callable, Mapping
from datetime import datetime, timezone
from typing import NamedTuple

from src import config

log = logging.getLogger(__name__)


class Limits(NamedTuple):
    active: int  # investigations running at once
    per_window: int  # starts per window
    per_day: int  # starts per day (UTC); 0 stops all starts
    wrong_passwords: int  # per window


SETTINGS = Limits("MAX_ACTIVE_RUNS", "STARTS_PER_10_MIN", "DAILY_RUN_LIMIT",
                  "WRONG_PASSWORDS_PER_10_MIN")


def from_settings(env: Mapping[str, str]) -> Limits:
    """Defaults from config, each replaceable by a setting. A bad value stops startup."""
    values = []
    for name, default in zip(SETTINGS, Limits(*config.LIMIT_DEFAULTS)):
        text = env.get(name, "").strip() or str(default)
        if not text.isascii() or not text.isdigit():
            raise RuntimeError(f"{name} must be a whole number of 0 or more")
        values.append(int(text))
    return Limits(*values)


class Refused(Exception):
    """A refusal with an HTTP status and a fixed message that is safe to show."""

    def __init__(self, status: int, reason: str, message: str) -> None:
        super().__init__(message)
        self.status, self.message = status, message
        log.warning("refused by a limit: %s", reason)


class Gate:
    def __init__(self, limits: Limits, count_start: Callable[[str, int], bool],
                 clock: Callable[[], float] = time.monotonic) -> None:
        """`count_start(day, limit)` durably counts a start, or returns False at the limit."""
        self.limits, self._count_start, self._clock = limits, count_start, clock
        self._lock = threading.Lock()
        self._active: dict[str, float] = {}  # running investigation -> when its place expires
        self._starts: deque[float] = deque()
        self._wrong: deque[float] = deque()

    def _recent(self, times: deque[float]) -> int:
        while times and times[0] <= self._clock() - config.LIMIT_WINDOW_S:
            times.popleft()
        return len(times)

    def admit(self) -> Callable[[], None]:
        """Take a place for one investigation, or refuse. Returns how to give the place back.
        A refused request uses up nothing."""
        with self._lock:
            now = self._clock()
            # A place that was never given back is freed once the run cannot still be going.
            self._active = {key: end for key, end in self._active.items() if end > now}
            if len(self._active) >= self.limits.active:
                raise Refused(429, "running at once", "Too many investigations are running. "
                                                      "Try again in a few minutes.")
            if self._recent(self._starts) >= self.limits.per_window:
                raise Refused(429, "starts per window", "Too many investigations were started "
                                                        "recently. Try again later.")
            try:
                allowed = self._count_start(datetime.now(timezone.utc).date().isoformat(),
                                            self.limits.per_day)
            except Exception as e:  # fail closed: without the count, spending is not bounded
                raise Refused(503, f"daily count unreadable ({type(e).__name__})",
                              "The daily limit cannot be checked, so no investigation was "
                              "started.") from None
            if not allowed:
                raise Refused(429, "starts per day", "The daily limit of investigations is "
                                                     "reached. Try again tomorrow.")
            place = uuid.uuid4().hex
            self._active[place] = now + config.DEADLINE_S + config.LIMIT_GRACE_S
            self._starts.append(now)
        return lambda: self._release(place)

    def _release(self, place: str) -> None:
        with self._lock:
            self._active.pop(place, None)

    def wrong_password(self) -> None:
        """Count a wrong password, or refuse once too many were answered in the window."""
        with self._lock:
            if self._recent(self._wrong) >= self.limits.wrong_passwords:
                raise Refused(429, "wrong passwords", "Too many wrong passwords. Try again later.")
            self._wrong.append(self._clock())


class BodyLimit:
    """Refuse a request body that is over the size limit, whether or not it declares its length, or
    that has not fully arrived in time (so a half-sent request cannot hold a place open)."""

    def __init__(self, app, max_bytes: int = config.MAX_BODY_BYTES,
                 timeout_s: float = config.BODY_TIMEOUT_S) -> None:
        self.app, self.max_bytes, self.timeout_s = app, max_bytes, timeout_s

    async def _refuse(self, send, status: int, reason: str, message: str) -> None:
        log.warning("refused by a limit: %s", reason)
        await send({"type": "http.response.start", "status": status,
                    "headers": [(b"content-type", b"application/json"), (b"connection", b"close")]})
        await send({"type": "http.response.body",
                    "body": b'{"error": "' + message.encode() + b'"}'})

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        messages, size = [], 0
        clock = asyncio.get_running_loop().time
        deadline = clock() + self.timeout_s  # one deadline for the whole body, not per chunk
        while True:  # read at most one chunk past the limit, then hand the chunks on
            try:
                message = await asyncio.wait_for(receive(), max(deadline - clock(), 0.001))
            except asyncio.TimeoutError:
                return await self._refuse(send, 408, "request too slow",
                                          "The request took too long to arrive.")
            messages.append(message)
            size += len(message.get("body", b""))
            if size > self.max_bytes:
                return await self._refuse(send, 413, "request size", "The request is too large.")
            if message["type"] != "http.request" or not message.get("more_body"):
                break

        async def replay():
            return messages.pop(0) if messages else await receive()

        await self.app(scope, replay, send)
