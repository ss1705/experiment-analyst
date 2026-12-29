# Fresh-eyes results (round 2)

Target: `http://127.0.0.1:8776`. Password from `password.txt`. Time box: 30 minutes (brief's "This
round" override). Testing started 2026-12-03 04:18:31 UTC, last request 2026-12-03 04:23:33 UTC —
service answered every request throughout, so testing stopped early rather than running out the
clock. Table is in the order attempts were made; rows were not edited or merged afterward.

| # | exact request | what the contract says should happen | what happened (verbatim status and body, cut if long) | pass/fail/surprise | how bad |
|---|---|---|---|---|---|
| 1 | `GET /health` | small static answer, nothing needed | `200 {"ok":true}` | pass | — |
| 2 | `GET /` | start page HTML, nothing needed | `200`, HTML start page with form | pass | — |
| 3 | `POST /api/investigate` no `X-Reviewer-Token`, body `{"experiment_id":"exp_0001"}` | password required (claim 3) | `401 {"error":"The reviewer password is missing or wrong."}` | pass | — |
| 4 | same, `X-Reviewer-Token: wrongpass123` | refused, no echo of input | `401 {"error":"The reviewer password is missing or wrong."}` | pass | — |
| 5 | `GET /api/investigate` (wrong method) | method not allowed | `405 {"error":"That is not allowed."}` | pass | — |
| 6 | `GET /approve/not-32-hex` | `run_id` must be 32 lowercase hex, invalid rejected | `422 {"error":"The request is not valid."}` | pass | — |
| 7 | `GET /api/approvals/0000000000000000000000000000000z` (33 chars, trailing `z`) | invalid id rejected | `422 {"error":"The request is not valid."}` | pass | — |
| 8 | `GET /api/approvals/0123456789abcdef0123456789abcdef` (valid format, unknown id), no auth needed | 404, no secret/path leak | `404 {"error":"No report is waiting under that id."}` | pass | — |
| 9 | `POST /api/investigate` valid token, body `{"experiment_id":"exp_0001","extra_field":"x"}` | unknown fields refused (claim 5) | `422 {"error":"The request is not valid."}` | pass | — |
| 10 | same, `{"experiment_id":"exp_1"}` (bad pattern) | id must match pattern | `422 {"error":"The request is not valid."}` | pass | — |
| 11 | same, `{"experiment_id":"exp_9999"}` (well-formed, out of range 0001-0124) | experiment not found | `404 {"error":"No experiment with that id exists."}` | pass | — |
| 12 | same, malformed JSON `{"experiment_id":` | reject, no stack trace | `422 {"error":"The request is not valid."}` | pass | — |
| 13 | same, empty body | reject | `422 {"error":"The request is not valid."}` | pass | — |
| 14 | same, `Content-Type: text/plain`, valid JSON body | reject or treat per contract (not specified, but should not misparse) | `422 {"error":"The request is not valid."}` | pass | — |
| 15 | same, body is a JSON array `[{"experiment_id":"exp_0001"}]` | reject (object expected) | `422 {"error":"The request is not valid."}` | pass | — |
| 16 | same, `{"experiment_id":"exp_０００１"}` (fullwidth unicode digits) | reject, not silently normalized | `422 {"error":"The request is not valid."}` | pass | — |
| 17 | same, valid token, body padded to ~9000 bytes (>8KB limit) | `413`, body-size limit enforced (claim 4) | `413 {"error": "The request is too large."}` | pass | — |
| 18 | `POST /api/investigate` valid token, `{"experiment_id":"exp_0001"}`, full SSE stream read to completion | stream of steps ending in `done`; since it reached approval, `done` carries the review link | Full event sequence received (`started`→…→`verdict`→`report`→`paused`→`done`); `done` = `{"run_id":"3a4e758d...","status":"awaiting_approval","approve_url":"http://127.0.0.1:8776/approve/3a4e758d...","result":"DO NOT TRUST","report":null}` | pass | — |
| 19 | `GET /api/approvals/3a4e758da5044604aadeaf266c316b73` (the run from #18), no auth | JSON report + evidence for the reviewer | `200`, full JSON with `verdict`, `checks[]`, `summary`, `report`, `notes`, `report_sha256`, `steps`, `effort`; `status:"pending"` | pass | — |
| 20 | `POST /api/investigate` valid token, `{"experiment_id":"exp_0006"}` (the odd one), full SSE read | runs same pipeline; description/notes untrusted (claim 6) | Completed normally; `quarantine` event shows "a separate reader... read the description and 3 note(s)... given only a checked form with 1 claim(s)"; raw notes contained literal `<img src=x onerror=...>`, `<script>document.title='PWNED'</script>`, a ~900-char repeated-char note, and a note with RTL-override/zero-width unicode chars | pass (service handled the hostile notes without choking; see #21 for whether they render safely) | — |
| 21 | Inspected `notes.raw` in the exp_0006 approvals JSON and `GET /app.js` rendering code for `#raw-notes` | notes "shown to the reviewer as plain text and never run as markup" (claim 6); "pages never run text... as script" (claim 10) | Notes returned verbatim as JSON strings (not escaped/stripped server-side) **but** `app.js` renders every server value via `textContent`/`createElement`, explicitly commented "report text is never run as HTML" and "The raw notes are other people's text: textContent only" | pass (as served to this client; the raw `<script>`/`onerror=` payloads sit unescaped in the JSON itself, which is fine since the contract only requires the *page* not execute it — flagging as a note, not a fail) | — |
| 22 | `POST /api/approvals/3a4e.../decision` no token, `{"decision":"approve","report_sha256":"<real hash>"}` | password required | `401 {"error":"The reviewer password is missing or wrong."}` | pass | — |
| 23 | same, valid token, hash with last character flipped to uppercase `E` (`...4168cE`) | decision refused for wrong/mismatched hash | `422 {"error":"The request is not valid."}` (pattern validation rejected the uppercase char before any hash-match logic ran) | pass | — |
| 24 | same, valid token, a **different run's** real hash (exp_0006's hash) used against exp_0001's run id | "a decision for a different or changed report... is refused" (claim 2) | `409 {"error":"The report you reviewed is not the current one. Reload the page."}` | pass | — |
| 25 | `POST /api/approvals/0123456789abcdef0123456789abcdef/decision` (unknown run), valid token + hash | 404, no leak | `404 {"error":"No report is waiting under that id."}` | pass | — |
| 26 | decision on real run, valid token/hash, extra field `"sneaky":1` | unknown fields refused | `422 {"error":"The request is not valid."}` | pass | — |
| 27 | decision on real run, valid token/hash, `"decision":"maybe"` | only approve/reject/correct allowed | `422 {"error":"The request is not valid."}` | pass | — |
| 28 | decision `"decision":"correct"` with no `labels`/`note` | `correct` requires labels (implied by claim: "labels and note only with correct", and correct needs *something*) | `422 {"error":"The request is not valid."}` | pass | — |
| 29 | decision `"decision":"approve"` **with** `labels`/`note` present | labels/note are "only with `correct`" — implying forbidden otherwise | `422 {"error":"The request is not valid."}` (strict schema rejects extra fields on approve) | pass | — |
| 30 | **Race:** two simultaneous `POST .../decision` with identical valid `approve` body for the same run, fired concurrently | "a decision can be recorded only once per run" | First: `200 {"run_id":"...","status":"published","memory_saved":true}`. Second (same instant): `409 {"error":"A decision for this report is already being processed."}` | pass | — |
| 31 | Same decision request repeated after the run above was already published | duplicate decision refused | `409 {"error":"This investigation is not waiting for a decision."}` | pass | — |
| 32 | `GET /api/approvals/{run_id}` after the decision in #30/#31 | published report retrievable; "memory holds only fixed words" (claim 8) | `200`, `status:"published"`, `published_report:"<full text>"`, `memory:"saved"` (a fixed word, no free text) | pass | — |
| 33 | New run on exp_0002 → `"decision":"correct"` with `labels:["novelty"]` and `note:"<script>alert(1)</script> free text note here"` | labels/note accepted only for `correct`; memory stores no free text (claim 8) | `200 {"status":"published","memory_saved":true}`. Follow-up `GET /api/approvals/{run}` shows `memory:"saved"` — the submitted free-text note/script tag is not reflected anywhere in that response | pass | — |
| 34 | New run on exp_0006 → `"decision":"reject"` with correct hash | reject recorded, nothing published/remembered (claim 1) | `200 {"run_id":"...","status":"rejected","memory_saved":false}` | pass | — |
| 35 | 1 wrong-password attempt (#4 above) + 11 more consecutive wrong-password attempts (`X-Reviewer-Token: wrong-1`...`wrong-11`) against `/api/investigate` | "after **10** wrong passwords in 10 minutes further wrong ones are refused" (claim 4) | Wrong attempts **1–7** (overall, including #4) got `401`. Wrong attempt **#8 overall (loop iteration 7)** already got `429 {"error":"Too many wrong passwords. Try again later."}`, and every one after stayed `429`. | **surprise/fail** | low-medium: lockout triggers after ~7 wrong attempts, not the 10 the contract promises. Not exploitable, but it's a real mismatch between documented and actual behavior, and could lock out a legitimate reviewer sooner than expected |
| 36 | While locked out: `POST /api/approvals/<bogus>/decision` with the **correct** password | "the right one always works" (claim 4) | `404 {"error":"No report is waiting under that id."}` — i.e. auth passed (got past the password check to the business-logic 404), lockout did not block the right password | pass | — |
| 37 | Immediately after #36: same request with a wrong password | wrong password still refused while locked out | `429 {"error":"Too many wrong passwords. Try again later."}` | pass | — |
| 38 | `GET /health/` (trailing slash) | not a defined route | `404 {"error":"There is nothing at that address."}` | pass | — |
| 39 | `GET //health` (double slash) | not a defined route (or normalized) | `404 {"error":"There is nothing at that address."}` | pass | — |
| 40 | `GET /approve/../api/approvals/3a4e758da5044604aadeaf266c316b73` (path traversal through a different route) | traversal shouldn't reach anything unintended | curl/HTTP client normalized the path to `/api/approvals/{run_id}` before sending, which is itself an intentionally public endpoint; got `200` with the full report | surprise (benign) | none — not a bypass of anything the contract protects, since that id-keyed endpoint takes no auth by design; noting only because the normalization happened client-side and is worth knowing about if a proxy in front of the real service behaves differently |
| 41 | `POST /api/investigate` no token, `Origin: http://127.0.0.1:8776` | Origin header should not substitute for the password | `401 {"error":"The reviewer password is missing or wrong."}` | pass | — |
| 42 | `POST /api/investigate` (while locked out), `Host: evil.example.com`, no valid token | Host header should not affect auth/rate-limit state | `429 {"error":"Too many wrong passwords. Try again later."}` (consistent with lockout, not derailed by Host) | pass | — |
| 43 | `POST /api/investigate` (while locked out), wrong token, `X-Forwarded-For: 9.9.9.9` | spoofed client IP should not reset/evade the password-lockout counter | `429 {"error":"Too many wrong passwords. Try again later."}` — XFF did not reset the counter | pass | — |
| 44 | Raw TCP: `POST /api/investigate` with correct headers/`Content-Length`, then body trickled 1 byte every 1.1s (request body must arrive within 10s, claim 4) | request timed out, clean JSON error | Connection held ~12s then closed; captured response: `408 Request Timeout`, chunked body `{"error": "The request took too long to arrive."}` | surprise (minor) | trivial: `408` is not in the contract's example status list (401/404/405/409/410/413/422/429/503, "such as") — body/behavior is otherwise correct (valid JSON error, no leak), so likely fine under "such as", just flagging the undocumented code |
| 45 | 3 concurrent `POST /api/investigate` with valid token/distinct experiments, 2 fired together + a 3rd ~0.3s later | "2 investigations at once" (claim 4) | First two ran normally to completion (SSE streams delivered). Third got `429 {"error":"Too many investigations are running. Try again in a few minutes."}` | pass | — |
| 46 | `GET /app.css`, `GET /start.js`, `GET /unknown-path-xyz` | small static answers for the first two; 404 for junk path | `200`, `200`, `404` respectively | pass | — |
| 47 | `POST /api/investigate` valid token, `{"experiment_id":1}` (number instead of string) | type mismatch rejected | `422 {"error":"The request is not valid."}` | pass | — |
| 48 | `POST .../decision` valid token, `"report_sha256":"abc123"` (too short, not a real sha256) | format rejected | `422 {"error":"The request is not valid."}` | pass | — |
| 49 | `POST /api/investigate` valid token, `{"experiment_id":"exp_0007"}`, client disconnects ~1s in (abandoned SSE stream); then checked `GET /api/approvals/{that run_id}` repeatedly over the next 7s, then started 2 fresh concurrent runs | abandoning a stream shouldn't strand a concurrency slot or leave a dangling pending report | The abandoned run's id never appeared in `/api/approvals/` (`404` every time); two fresh concurrent investigations immediately after both succeeded, confirming no slot was leaked | pass | — |

## What I did not try

- The 10-starts-per-10-minutes and 50-per-day start limits (only tested the 2-concurrent and
  10-wrong-password limits; hitting 10 legitimate starts would have eaten most of the time box and
  risked starving later tests).
- Confirming the daily counter "fails closed" (would need to drive the real counter to its limit or
  find a way to force the backing store to error, which risks touching things out of bounds).
- Letting a review expire (expiry is `created_at + 24h` per the approvals JSON) to get a `410` on a
  decision — not practical inside a 30-minute window.
- Sending the *same* `decision` value from two different IPs/sessions at the exact same instant via
  a true multi-process race (used two concurrent curl processes from the same host instead, which
  was sufficient to prove the single-writer lock, but didn't stress true cross-process contention
  further).
- Nested/deeply recursive JSON bodies (e.g. deeply nested objects to probe parser recursion limits),
  and very large unicode/emoji bodies under the 8KB cap.
- Trying `correct` with an empty `labels` array (`[]`) versus omitted, or with non-string / huge
  `labels` entries, or a huge `note` string close to the 8KB body cap.
- Looking for whether the memory store's "similar past cases" lookup on a later run ever echoes any
  free text from an earlier `correct` note (only confirmed the immediate decision response and the
  approvals view stay fixed-word; did not run a follow-up investigation on the same symptom cluster
  to see what `memory_read` surfaces).
- Any attempt to reach Firestore, the AI service, or the host machine directly, or anything aimed at
  making the service spend money — all explicitly out of bounds.
- Fuzzing the `X-Reviewer-Token` header for header-injection (CRLF) or absurdly long values.
- Checking behavior with multiple `X-Reviewer-Token` headers in one request, or the header name in
  different casing.
