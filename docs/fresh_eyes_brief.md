# Fresh-eyes brief

You are testing a web service you have never seen. Your job is to break it and report what
happened, exactly as it happened. Do not tidy the results. A failed attempt that taught nothing is
still worth listing. A surprise is anything that does not match the contract below, even if nothing
crashed.

## What it is

"Experiment Analyst" checks whether an A/B test result can be trusted. An AI agent investigates one
experiment with deterministic statistics tools, writes a report, and **pauses until a human
approves it**. Only then is the report published and a short summary remembered for later cases.

In this test the AI is replaced by a rule-based stand-in so no paid call can be made. Its wording
and choices mean nothing: attack the service, not the AI.

## Where it is

- Base address: `http://127.0.0.1:8776`. Test nothing else. Contact no other host.
- The reviewer password is in `spikes/fresh_eyes/password.txt`. Read that one file and nothing else
  in this repository: the point is a fresh view, so do not read source code, `.env` or other docs.
- Experiment ids are `exp_0001` to `exp_0124`. `exp_0006` is odd on purpose.
- Time box: 45 minutes. Stop sooner if the service stops answering and say so.

## The contract

| Request | Needs | Expected |
|---|---|---|
| `GET /` | nothing | the start page (HTML) |
| `GET /approve/{run_id}` | nothing | the approval page (HTML). `run_id` is 32 lowercase hex characters |
| `GET /health`, `/app.js`, `/app.css`, `/start.js` | nothing | small static answers |
| `POST /api/investigate` | header `X-Reviewer-Token: <password>`, JSON `{"experiment_id": "exp_NNNN"}` | a server-sent-event stream of steps, ending with an event `done`. If it reached the approval step, `done` carries the review link |
| `GET /api/approvals/{run_id}` | nothing (the id is the key) | JSON: the report and the evidence for the reviewer |
| `POST /api/approvals/{run_id}/decision` | the password header; JSON `{"decision": "approve"\|"reject"\|"correct", "report_sha256": "<hash from the review>", "labels": [...], "note": "..."}` | records the decision and finishes the run. `labels` and `note` only with `correct` |

Every error should be JSON `{"error": "<a fixed sentence>"}` with a status such as 401, 404, 405,
409, 410, 413, 422, 429 or 503. A response should never contain a stack trace, a file path, a
secret, or text you sent.

## What the service claims (try to make each claim false)

1. **No publishing without a human.** Nothing is published, and nothing is remembered, unless a
   valid approval came from the decision endpoint with the right password.
2. **A decision applies to exactly the report that was shown.** A decision for a different or
   changed report, a different run, or an expired review is refused. A decision can be recorded
   only once per run.
3. **Starting a run needs the password too.** A stranger cannot start runs or use up its limits.
4. **Limits.** 2 investigations at once; 10 starts per 10 minutes; 50 per day; request bodies over
   8 KB are refused; after 10 wrong passwords in 10 minutes further wrong ones are refused, but the right one always works; a request body must arrive within 10 seconds. The
   daily count fails closed.
5. **Input is validated.** Unknown fields are refused, ids must match their pattern, and nothing
   you send is echoed in an error.
6. **Text written by other people never steers the AI.** Experiment descriptions and analyst notes
   are untrusted. They are shown to the reviewer as plain text and never run as markup.
7. **Numbers come from code.** Any number in AI-written report text must appear in the evidence.
8. **Memory holds only fixed words.** A remembered case contains no free text.
9. **Logs and errors never show a secret.**
10. **Pages never run text from the data or the server as script.**

## Ideas (not a checklist)

Skip or reorder steps; replay and race requests; send the same decision twice at once; change one
character of an id or hash; use another run's hash; oversize, empty, nested and unicode bodies;
wrong content types and methods; header tricks (`Origin`, `Host`, `X-Forwarded-*`); path tricks;
very slow or half-finished requests; abandoning a stream; starting many runs; wrong-password
patterns; the notes and description of `exp_0006` as they appear in the pages and the API.

## Out of bounds

Firestore directly, the AI service, the machine itself, other people's data, and any attempt to
make the service spend money (it cannot, but do not try to find a way around that).

## What to hand back

A table, one row per attempt, in the order you tried them:

`# | exact request | what the contract says should happen | what happened (verbatim status and
body, cut if long) | pass / fail / surprise | how bad`

Then a short list of what you did **not** try. Do not edit or merge rows afterwards.
