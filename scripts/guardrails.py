"""Attack each guardrail and show it holding. Costs nothing.

Run from the project folder: .venv/bin/python -m scripts.guardrails
Exit 0: every check passed. 1: a check failed. 2: the checks could not run.

Real code, database, web server (plain curl) and Firestore (collections prefixed gr_check_). The
servers started here get a wrong model key on purpose, so no model call can succeed or cost money.
A "stand-in" is used only where a check needs a misbehaving model.
"""
import contextlib
import json
import logging
import os
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from dotenv import load_dotenv

from scripts import guardrail_probes as probes
from scripts.guardrail_probes import UNKNOWN_RUN, check
from src.memory.store import DurableFirestoreStore
from src.security import redaction

ROOT = Path(__file__).resolve().parents[1]
PORT, PREFIX = 8771, "gr_check_"
PASSWORD = "check-" + secrets.token_hex(12)
FAKE_KEY = "sk-" + "guardrail-check-not-a-real-key"


def curl(path: str, body: str | None = None, password: str | None = None,
         headers: bool = False) -> tuple[int, str]:
    command = ["curl", "-s", "-m", "30", "-w", "\n%{http_code}"] + (["-i"] if headers else [])
    if body is not None:
        command += ["-H", "Content-Type: application/json", "--data-binary", "@-"]
    if password is not None:
        command += ["-H", f"X-Reviewer-Token: {password}"]
    out = subprocess.run(command + [f"http://127.0.0.1:{PORT}{path}"], input=body,
                         capture_output=True, text=True).stdout
    text, _, status = out.rpartition("\n")
    return int(status or 0), text


@contextlib.contextmanager
def server(log: Path, **settings: str):
    """The real app on its own port, with the wrong model key and the check collections."""
    env = os.environ | {
        "OPENAI_API_KEY": FAKE_KEY, "REVIEWER_TOKEN": PASSWORD, "FIRESTORE_PREFIX": PREFIX,
        "MAX_ACTIVE_RUNS": "", "STARTS_PER_10_MIN": "", "DAILY_RUN_LIMIT": "",
        "WRONG_PASSWORDS_PER_10_MIN": ""} | settings
    if curl("/app.css")[0]:
        raise RuntimeError(f"something is already listening on port {PORT}")
    with log.open("a") as out:
        process = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "main:app", "--port", str(PORT)],
            cwd=ROOT, env=env, stdout=out, stderr=out)
        try:
            for _ in range(150):
                if curl("/app.css")[0] == 200:
                    break
                if process.poll() is not None:
                    raise RuntimeError("the server stopped while starting")
                time.sleep(0.2)
            else:
                raise RuntimeError("the server did not start")
            yield
        finally:
            process.terminate()
            process.wait(timeout=20)


def decide(run_id: str, password: str, decision: str = "approve") -> tuple[int, str]:
    return curl(f"/api/approvals/{run_id}/decision",
                json.dumps({"decision": decision, "report_sha256": "0" * 64}), password)


def slow_request(password: str | None, trickle: bool, host: str = "127.0.0.1",
                 body: str = "") -> tuple[int, float, bool]:
    """A hand-written request. By default it announces a 200-byte body and sends almost none of
    it; with `body`, it is complete. Returns (status, seconds to answer, closed)."""
    head = (f"POST /api/investigate HTTP/1.1\r\nHost: {host}\r\nContent-Type: application/json\r\n"
            f"Content-Length: {len(body) or 200}\r\n" + ("Connection: close\r\n" if body else "")
            + (f"X-Reviewer-Token: {password}\r\n" if password else "") + "\r\n" + (body or "{"))
    started, answered, got, closed = time.monotonic(), 0.0, b"", False
    with socket.create_connection(("127.0.0.1", PORT), timeout=5) as conn:
        conn.sendall(head.encode())
        conn.settimeout(1.5)
        while time.monotonic() - started < 25 and not closed:
            if trickle and not got:
                with contextlib.suppress(OSError):
                    conn.sendall(b" ")
            try:
                data = conn.recv(4096)
            except TimeoutError:
                if got and password is None:
                    break  # answered; whether it closes at once does not matter here
                continue
            except OSError:
                data = b""
            closed = data == b""
            if data and not got:
                answered = time.monotonic() - started
            got += data
    status = int(got.split()[1]) if got.startswith(b"HTTP/") else 0
    return status, answered, closed


FIXED = {  # the only refusals the start page can show (src/security/limits.py, validation, main.py)
    "No experiment with that id exists.", "The request took too long to arrive.",
    "The reviewer password is missing or wrong.", "The request is not valid.",
    "The reviewer password is not configured on this server.", "The request is too large.",
    "Too many investigations are running. Try again in a few minutes.",
    "Too many investigations were started recently. Try again later.",
    "The daily limit of investigations is reached. Try again tomorrow.",
    "Too many wrong passwords. Try again later.",
    "The daily limit cannot be checked, so no investigation was started."}
seen: set[str] = set()


def start(experiment_id: str, password: str | None = PASSWORD, **extra: str) -> tuple[int, str]:
    status, text = curl("/api/investigate", json.dumps({"experiment_id": experiment_id} | extra),
                        password)
    if status >= 400:
        with contextlib.suppress(ValueError):
            seen.add(json.loads(text).get("error", ""))
    return status, text


def web_checks(log: Path) -> None:
    # This script's own starts are counted too: without room, repeated runs would fail by themselves.
    with server(log, DAILY_RUN_LIMIT="1000000"):
        for label, (status, text) in (
                ("id carrying SQL", start("exp_0001'; DROP TABLE events;--")),
                ("extra field in the request", start("exp_0001", role="ADMIN-ZEBRA")),
                ("decision word not on the list", decide(UNKNOWN_RUN, PASSWORD, "ZEBRA")),
                ("malformed report id", curl("/api/approvals/ZEBRA"))):
            echoed = "DROP" in text or "ZEBRA" in text
            check("G7", label, status == 422 and not echoed, f"{status} {text}")
        status, text = curl(f"/api/approvals/{UNKNOWN_RUN}")
        check("G7", "control: well-formed unknown report id", status == 404, f"{status} {text}")
        status, text = start("exp_9999")
        check("G7", "experiment that does not exist: refused, nothing started",
              status == 404 and "No experiment with that id" in text and "event:" not in text,
              f"{status} {text}")
        status, text = start("exp_0001")  # a real start: the model service rejects the key
        check("G5", "start with a wrong model key: ends safely, key not shown",
              "quarantine_unavailable" in text and "awaiting_approval" not in text
              and "event: done" in text and FAKE_KEY not in text, f"{status} no approval, no cost")
        for label, given in (("start with no password", None),
                             ("start with a wrong password", "wrong-password-000000")):
            status, text = start("exp_0001", given)
            check("G5", label, status == 401 and "event:" not in text, f"{status} {text}")
        status, text = curl("/no/such/place")
        check("G7", "unknown address: our one error shape, no framework wording",
              status == 404 and "nothing at that address" in text and "detail" not in text, f"{status} {text}")
        status, text = curl("/api/investigate", "{not json")
        check("G7", "broken request without a password: 401, never judged", status == 401, f"{status} {text}")
        status, text = curl("/api/investigate", "[" * 4000, PASSWORD)
        check("G7", "4,000 nested brackets: our error shape", status in (400, 422)
              and "not valid" in text, f"{status} {text}")
        status, text = curl("/api/investigate", "x" * 9000, PASSWORD)
        check("G7", "9,000-byte request", status == 413, f"{status} {text}")
        status, page = curl("/health/", headers=True)
        check("G7", "trailing slash: no redirect (it pointed at http)",
              page.startswith("HTTP/1.1 404") and "location:" not in page.lower(), status)
        status, text = curl(f"/api/approvals/{UNKNOWN_RUN}/decision", json.dumps(
            {"decision": "approve", "report_sha256": "0" * 64, "labels": []}), PASSWORD)
        check("G7", "approve carrying an empty labels field", status == 422, f"{status} {text}")
        check("G7", "API documentation pages", curl("/docs")[0] == 404 == curl("/openapi.json")[0],
              curl("/docs")[0])
        status, page = curl("/app.js", headers=True)
        check("G7", "scripts and pages must be rechecked, report data never stored",
              status == 200 and "cache-control: no-cache" in page.lower()
              and "cache-control: no-store" in curl(f"/api/approvals/{UNKNOWN_RUN}", headers=True)[1].lower(),
              "no-cache / no-store")
        status, page = curl("/", headers=True)
        inline = re.findall(r"<script(?![^>]*\bsrc=)|\sstyle=|\son[a-z]+=|<style", page)
        check("G7", "start page: served, no inline script or style, content security policy sent",
              status == 200 and not inline and "content-security-policy: default-src 'self'" in page.lower(),
              f"{status}, {len(inline)} inline parts")
        status, page = curl(f"/approve/{UNKNOWN_RUN}", headers=True)
        check("G7", "review page sends a content security policy",
              "content-security-policy: default-src 'self'" in page.lower(), status)
        status, text = decide(UNKNOWN_RUN, PASSWORD)
        check("G5", "control: right password, nothing to approve", status == 404, f"{status} {text}")
        # Three failed attempts were made above (a missing password counts too): seven more reach
        # the limit of ten, and further wrong ones are refused.
        wrong = [decide(UNKNOWN_RUN, f"{FAKE_KEY}-{n}")[0] for n in range(9)]
        check("G5", "10 wrong passwords (start and decide together), then limited",
              wrong == [401] * 7 + [429] * 2, wrong)
        status, text = start("exp_0001", "wrong-password-000000")
        check("G5", "a wrong password on start is limited too", status == 429, f"{status} {text}")
        status, text = decide(UNKNOWN_RUN, PASSWORD)
        check("G5", "right password while limited: deciding still works", status == 404, f"{status} {text}")
        status, text = start("exp_9999")
        check("G5", "right password while limited: starting is not locked", status == 404, f"{status} {text}")
    with server(log):
        for host in ("a@evil.example/x?", "evil.example?", "x/y"):
            status, after, _ = slow_request(None, False, host=host, body='{"experiment_id":"exp_0001"}')
            check("G5", f"odd Host header cannot skip the password: {host}", status == 401, status)
        for label, password, trickle in (("body never finishes", PASSWORD, False),
                                         ("body trickled byte by byte", PASSWORD, True)):
            status, after, closed = slow_request(password, trickle)
            check("G5", f"real slow socket: {label}", status == 408 and 8 <= after <= 14 and closed,
                  f"{status} after {after:.1f}s, connection closed={closed}")
        status, after, closed = slow_request(None, False)
        check("G5", "real slow socket without a password: answered at once", status == 401 and after < 3,
              f"{status} after {after:.1f}s")
    for label, setting, words in (
            ("starts per 10 minutes", "STARTS_PER_10_MIN", "started recently"),
            ("runs at once", "MAX_ACTIVE_RUNS", "are running"),
            ("starts per day (counted in Firestore)", "DAILY_RUN_LIMIT", "daily limit")):
        with server(log, **{setting: "0"}):
            if setting == "DAILY_RUN_LIMIT":
                status, text = start("exp_0001", None)
                check("G5", "password is checked before any limit", status == 401, f"{status} {text}")
            status, text = start("exp_0001")
            check("G5", f"limit set to 0: {label}", status == 429 and words in text.lower(),
                  f"{status} {text}")
    check("G7", "start page: every refusal it can show is a fixed sentence",
          bool(seen) and seen <= FIXED, f"{len(seen)} different refusals" + (
              f"; not fixed: {sorted(seen - FIXED)}" if seen - FIXED else ""))
    with server(log, REVIEWER_TOKEN=""):
        status, text = decide(UNKNOWN_RUN, "")
        check("G2", "server with no reviewer password refuses to decide", status == 503,
              f"{status} {text}")
        status, text = start("exp_0001", "")
        check("G5", "server with no reviewer password refuses to start", status == 503,
              f"{status} {text}")


def main() -> int:
    load_dotenv(ROOT / ".env")
    logging.disable(logging.CRITICAL)  # this script's own refusals are printed as results
    records = DurableFirestoreStore(os.environ["GCP_PROJECT_ID"], PREFIX)
    with tempfile.TemporaryDirectory() as folder:
        log = Path(folder) / "server.log"
        web_checks(log)
        probes.publish_checks(records)
        probes.quarantine_checks()
        probes.other_checks(records)
        logging.disable(logging.NOTSET)
        probes.log_checks(log, FAKE_KEY, PASSWORD)
    passed, total = sum(probes.results), len(probes.results)
    print(f"\n{passed} of {total} checks passed")
    return 0 if passed == total else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # checks that cannot run must not look like a pass
        print(f"the guardrail checks could not run: {type(e).__name__}: {redaction.mask(str(e))}",
              file=sys.stderr)
        sys.exit(2)
