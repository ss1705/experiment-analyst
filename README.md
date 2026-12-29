# Experiment Analyst

An agent that investigates A/B-test results. Given an experiment, it plans which problems to look for, tests them with deterministic statistics tools, **changes its working
story when a check contradicts the headline and adds further looks**, writes a report, **pauses until a human approves it**, and keeps the
human-verified outcome in durable memory. LangGraph agent, FastAPI service, plain HTML pages,
Firestore, Cloud Run.

The question it answers: *can this experiment's headline result be trusted?* The answer is one of
**TRUST**, **DO NOT TRUST** or **CANNOT TELL**, derived by code (`rules.ladder`), never chosen by a
model. The model chooses which checks to run and which flagged problems it accepts; every number the model writes into a report is checked against the tool results (except the words
"one" and "two"; a reviewer's own correction note is not checked).

## How a run goes

```mermaid
flowchart LR
  start["Start page<br/>password"] --> quarantine["Quarantine<br/>untrusted text becomes a checked form"]
  quarantine --> recall["Recall memory<br/>similar approved cases"]
  recall --> plan["Plan<br/>ranks possible causes"]
  plan --> checks["Checks"]
  checks <-->|"revise the story"| revise["Revise"]
  checks --> judge["Separate judge<br/>sees check results only"]
  judge --> report["Report<br/>code writes verdict and numbers"]
  report --> approval["Approval page<br/>password; approve, correct or reject"]
  approval --> publish["Published and remembered"]
```

1. **Quarantine.** Descriptions and analyst notes are written by anyone. A separate model call with
   no tools reads them and fills a form; code validates each field. The agent sees only the checked
   claims. The reviewer sees the raw text, labelled untrusted.
2. **Plan, check, revise.** The investigator ranks the possible problems (broken split, logging
   bug, user mix, fading lift), runs the checks, and after each one revises its working story and
   plan. Code also compares the events the test does not measure; if they differ and no found
   problem explains it, the model can test single slices, and code decides whether one confines it. After a flag the model can take a second look with that problem corrected (for example the user mix
   on cleaned data), because one problem can hide or fake another; code requires a corrected estimate.
3. **Judge.** A separate call, which sees check results and nothing else, says which flagged
   problems are real. Code turns that into the verdict.
4. **Report.** Code writes the findings and numbers; the model adds a short explanation whose every
   number is checked against the facts.
5. **Pause.** The run stops at LangGraph `interrupt()`. The state is in Firestore, so it survives a
   restart. A reviewer opens the link, reads the evidence and approves, corrects or rejects.
6. **Publish and remember.** Only an approval created by the decision endpoint (needs the password)
   publishes. Memory stores fixed words and numbers, never text.

## Architecture at a glance

The deployed system: one Cloud Run service; everything that must survive a restart is in Firestore.

```mermaid
flowchart TB
  starter["Starter's browser<br/>password, live steps"]
  reviewer["Reviewer's phone<br/>review link, password, decision"]
  subgraph run["Cloud Run service (0 to 1 instance, non-root container)"]
    api["FastAPI + two static pages<br/>input checks, limits, password"]
    agent["LangGraph agent<br/>runs inside the streaming request"]
    duck[("DuckDB file in the image<br/>experiments, read-only, no answer key")]
  end
  fs[("Firestore<br/>paused runs, reviews, approvals,<br/>published reports, memory, daily start count")]
  sm["Secret Manager<br/>model key, reviewer password"]
  oa["OpenAI API<br/>gpt-5.5, the agent's model"]
  starter <--> api
  reviewer <--> api
  api --> agent
  agent --> duck
  agent --> oa
  agent <--> fs
  api <--> fs
  sm -.-> run
```

The graph the agent runs (`src/agent/graph.py`). Blue steps call the model, green steps are code, and
yellow is a person. Untrusted text stops at quarantine: a reader with no tools fills a form that code
checks.

```mermaid
flowchart TB
  intake["intake<br/>facts, headline, other events"] --> quarantine["quarantine<br/>tool-less reader; code checks its form"]
  quarantine --> recall["recall_memory<br/>similar approved cases, as hints"]
  recall --> plan["plan<br/>ranks four possible causes"]
  plan --> test["test_hypothesis<br/>one deterministic check"]
  test --> verify["verify_revise<br/>code updates the story; model picks the next check"]
  verify -->|next check| test
  verify -->|no check left| judge["judge<br/>sees check results only; accepts or doubts flags"]
  judge -->|missing check| verify
  judge --> draft["draft_report<br/>code writes verdict and numbers; model explains"]
  test -.->|cannot judge, fails or out of budget| draft
  verify -.->|cannot judge, fails or out of budget| draft
  draft --> submit["submit_review<br/>writes what the reviewer will see"]
  submit --> approval["human_approval<br/>a real interrupt(): the run stops until a decision"]
  approval -->|approve or correct| publish["publish<br/>only with a matching approval record"]
  approval -->|reject| endReject(["END: nothing published or kept"])
  publish --> memory["write_memory<br/>fixed words and numbers only"]
  memory --> endDone([END])
  draft -.->|not concluded: never offered for approval| endNo([END])
  classDef model fill:#dbe4f7,stroke:#3b5bb5
  classDef code fill:#dff2e1,stroke:#3a8a4a
  classDef person fill:#fff1c4,stroke:#b8901c
  class quarantine,plan,verify,judge,draft model
  class intake,recall,test,submit,publish,memory code
  class approval person
```

## The verdict rules

Code reads this table from the top; the first line that applies wins (`src/agent/rules.py` `ladder`).

| Step | Question | Verdict |
|---|---|---|
| 1 | Can the data be judged at all? No check gave an answer and none found a problem | CANNOT TELL (couldn't judge, or doubted) |
| 2 | Did a check find a problem that the agent accepts? | DO NOT TRUST |
| 3 | Is a problem doubted, the data damaged, or a check or the headline unanswered? | CANNOT TELL (couldn't judge, or doubted) |
| 4 | Could the headline difference be luck? | CANNOT TELL (judged, but no clear difference) |
| 5 | Otherwise: everything checked, clean and clear | TRUST |

TRUST means checked, nothing wrong, and the difference is real (a clear loss counts too). Damaged data
includes an unexplained difference between the groups in the events the test does not measure; if
code confirms the difference sits in one slice, it is a logging-bug flag the agent may accept, with
no corrected estimate. A reviewer's correction replaces the result and is published as the
reviewer's call. Code comments that cite `PLANNING.md` 3.7 mean these rules; that and other section
numbers in comments refer to the working plan, which is not published.

## The three advanced features

| Feature | What to look at |
|---|---|
| Planning with self-correction | the trace's "Changed its view" and "Added a second look" lines; `revision` events |
| Human-in-the-loop approval | the approval page; the pause is a real `interrupt()`; rejecting publishes nothing |
| Long-term memory | "Looked in memory for similar past cases" in the trace; cases are written only after approval |

Who does what in the first feature: code records each change of the working story, runs the verdict rules
and requires the four standard checks; the model ranks the causes, picks the next check, adds second
looks (mostly of the kinds its instructions name), chooses which slices to test and says which
flags it accepts. Memory changed the order of checks and, in two of six pairs, the second looks (`exp_0045` added one,
`exp_0047` tested a different run of days); it never changes a verdict directly. On the 56 reported
experiments, plain code with the same checks and no model ties the agent at 52/56 (evaluation report
section 2.5); the model's measured contribution is that it differs on 4 of 59 experiments (`exp_0063`, `exp_0110`
and `exp_0091` right, `exp_0122` wrong), and it gets 3 of 3 adaptive experiments against 1 of 3 for
plain code (too few to conclude).

## Safety

Six guardrails (G2 to G7) exist as code or architecture, none as a prompt rule (G1, a SQL guard, was
dropped because there is no SQL tool). Details, the threat model, the six real injection attacks
and what was not tested are in [`SECURITY_AUDIT.md`](SECURITY_AUDIT.md).

| | Guardrail |
|---|---|
| G2 | publish gate: an approval record for this run and this exact report |
| G3 | quarantine of untrusted text; a separate judge that never sees it |
| G4 | number check on model-written report text |
| G5 | limits: concurrency, starts per window and per day, body size, arrival time (not effective behind Cloud Run, see the security audit), wrong-password limit, per-run budgets |
| G6 | memory accepts fixed words only, only after approval |
| G7 | input validation, one error shape, security and cache headers |

## Quick start

Requires Python 3.11 and a Google Cloud project with Firestore (Native mode) and an OpenAI key.

```
python3.11 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env        # fill in OPENAI_API_KEY, REVIEWER_TOKEN (16+ characters), GCP_PROJECT_ID
.venv/bin/python -m evals.generate_experiments     # builds data/experiments.duckdb and the answer key
.venv/bin/uvicorn main:app --port 8080             # then open http://localhost:8080
```

Firestore needs credentials on the machine (`gcloud auth application-default login`). The start
page asks for the experiment id (for example `exp_0109`) and the reviewer password.

Checks that need no model and no money (saved output in [`docs/evidence/`](docs/evidence/)):

```
.venv/bin/python -m unittest discover -s tests -t .   # 19 tests
.venv/bin/python -m scripts.guardrails                # checks each guardrail, with controls
.venv/bin/python -m evals.score_check                 # scorers on hand-made answers
.venv/bin/python -m evals.run_check                   # run rules of the evaluation
.venv/bin/python scripts/secret_scan.py               # secrets in the project files
.venv/bin/python -m scripts.code_map --check          # this README's map matches the code
```

## Deploying to Cloud Run

Run the quick start's `evals.generate_experiments` step first: the upload includes
`data/experiments.duckdb`. All commands run from the project folder.

```
PROJECT=your-project-id
NUMBER=$(gcloud projects describe "$PROJECT" --format='value(projectNumber)')

# once per project
gcloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com \
  firestore.googleapis.com secretmanager.googleapis.com --project "$PROJECT"
gcloud firestore databases create --location=us-central1 --project "$PROJECT"
gcloud iam service-accounts create analyst-runtime --project "$PROJECT"
gcloud projects add-iam-policy-binding "$PROJECT" --role roles/datastore.user \
  --member "serviceAccount:analyst-runtime@$PROJECT.iam.gserviceaccount.com"

# each value is typed at a hidden prompt, never written to a file or the shell history
for NAME in openai-api-key reviewer-token; do
  printf '%s: ' "$NAME"; read -rs VALUE; echo
  printf %s "$VALUE" | gcloud secrets create "$NAME" --data-file=- --project "$PROJECT"
  gcloud secrets add-iam-policy-binding "$NAME" --project "$PROJECT" --role roles/secretmanager.secretAccessor \
    --member "serviceAccount:analyst-runtime@$PROJECT.iam.gserviceaccount.com"
done
unset VALUE

gcloud run deploy analyst --source . --region us-central1 --project "$PROJECT" \
  --service-account analyst-runtime@"$PROJECT".iam.gserviceaccount.com --allow-unauthenticated \
  --max-instances 1 --min-instances 0 --cpu 1 --memory 1Gi --timeout 600 \
  --set-env-vars "GCP_PROJECT_ID=$PROJECT,FIRESTORE_PREFIX=cloud_,LLM_MODEL=gpt-5.5,DAILY_RUN_LIMIT=15,PUBLIC_BASE_URL=https://analyst-$NUMBER.us-central1.run.app" \
  --set-secrets "OPENAI_API_KEY=openai-api-key:1,REVIEWER_TOKEN=reviewer-token:1"
```

The runtime account gets Firestore access on the project and read access to the two secrets only. Only the files listed by an allowlist in `.gcloudignore` are
uploaded (the app, its source, the web pages and the database); the image runs as a non-root user and
its files are owned by root.

### Alternative deployment topology: LangGraph on Cloud Run with Firestore

Instead of an agent platform such as OpenClaw or Hermes, this project runs its own LangGraph
service on Cloud Run, with Firestore as the system of record.

- **The workload** is one request-and-response investigation with one human decision in the middle. An
  agent platform would add a runtime to maintain without adding anything this needs.
- **Control of the flow.** Verdict rules, the judge, the approval pause and the guardrails are steps
  and boundaries in one explicit graph that can be read in the source.
- **Durability.** Long-term state has to survive instance replacement. The paused run,
  approvals, published reports and memory are all in Firestore; nothing that must last is in the process.
- **A non-developer approval surface.** The hosted address gives a review link that opens on a phone.
- **Observability.** Request and application logs go to Cloud Logging, as for any Cloud Run service.

**The trade-off.** To cost nothing while idle, the service switches off. The first visit afterwards is
slow (18 to 34 seconds after short breaks), and after hours idle it has returned an error until
retried. Keeping one copy running (`--min-instances 1`) avoids this.

## Evaluation

A seeded generator builds synthetic experiments with planted problems and an answer key that the
agent and the image never see. The harness (`evals/`) runs the agent on 56 reported and 3 adaptive
experiments, repeats 8 of them twice more, compares against a one-call baseline on the same 59, and
runs a memory comparison on 6 held-out experiments (memory off and on, once each, so a small
difference could be chance). The product code under `src/`, the harness, scorers, seeds, data and answer key are hashed and frozen
before the paid runs, and the scorers are tested on hand-made answers and by deliberate breaks. The method, the
results and the limits are in [`evaluation_report.md`](evaluation_report.md). In short:
the agent was correct on 52 of 56 reported synthetic experiments and a one-call baseline that sees only a dashboard on 21, a gap that mostly shows what the checks add (evaluation report, section 2.5). We found a failure, randomly lost records reported as TRUST, and
improved it with a check on unmeasured events (sections 2.6 and 2.7).
The slides are in [`technical_presentation.pdf`](technical_presentation.pdf).

### Checking the reported numbers

The frozen answer key, `evals/ground_truth.json`, is rebuilt by the generator below and is not stored in the repository (the agent, its tools and
the container image never read or contain it). The database is rebuilt from the frozen seeds:

```
.venv/bin/python -m evals.generate_experiments   # database and answer key from evals/seeds.json
.venv/bin/python -m evals.freeze --check         # both must match the hashes in evals/frozen.json
.venv/bin/python -m evals.metrics                # recomputes the tables from the saved run records
```

## State schema

Copied from `src/agent/state.py` by `scripts/code_map.py`.

<!-- STATE:START -->
```python
class GraphState(TypedDict, total=False):
    run_id: str
    experiment_id: str
    facts: dict  # structured experiment facts only, no free text
    note_check: dict  # what the quarantine let through: checked claims, rejections, flag; no text
    symptoms: list[str]  # fixed words describing the case, for finding similar ones
    prior_cases: list[dict]  # similar remembered cases: hints, never evidence
    approval: dict  # the stored approval record, set only when a report is published
    plan: list[PlanItem]
    evidence: list[Evidence]
    next_action: dict | None  # the check chosen to run next
    judge_note: str | None  # code's message when the judge needs a check not yet run
    judge_rejections: int  # decisions the code rules have refused
    story: dict  # the working conclusion, derived from the evidence
    revisions: list[dict]  # every change to the story or the plan, with its cause
    verdict: dict | None
    report: str
    budget: dict
    # running | concluded | no_conclusion | insufficient_data | budget_exhausted | llm_error |
    # cannot_investigate | error | awaiting_approval | published | rejected | publish_refused
    status: str
    events: Annotated[list[dict], operator.add]  # the trace, append-only
```
<!-- STATE:END -->

## Map from features to code

Line numbers are read from the code and checked by `python -m scripts.code_map --check`.

<!-- MAP:START -->
| Category | Claimed Feature / Guardrail / Eval | Source File(s) & Line Numbers | Key Class / Function | Notes / Scope |
|---|---|---|---|---|
| Advanced Feature 1 | Multi-step planning with self-correction | `src/agent/planner.py` (L29-L53, L71-L150)<br>`src/agent/rules.py` (L102-L118, L134-L148)<br>`src/agent/judge.py` (L29-L57)<br>`src/tools/other_events.py` (L82-L91, L119-L141)<br>`src/agent/graph.py` (L68-L108) | `plan_node`, `verify_revise_node`, `update_plan`, `ladder`, `judge_node`, `other_events_check`, `slice_check`, `build_graph` | Plan and working story revised after each check; the model picks slices of the unmeasured events to test; a separate judge accepts flags; code sets the verdict. |
| Advanced Feature 2 | Human-in-the-loop approval | `src/agent/approval.py` (L53-L59, L84-L104)<br>`src/review.py` (L53-L92)<br>`web/approve.js` (L179) | `approval_interrupt`, `publish_node`, `decide` | Real `interrupt()` saved in Firestore; a review page; only the decision endpoint creates an approval. |
| Advanced Feature 3 | Long-term memory | `src/memory/store.py` (L13-L82)<br>`src/memory/cases.py` (L74-L91)<br>`src/agent/recall.py` (L11-L28, L31-L42) | `DurableFirestoreStore`, `similar`, `recall_node`, `remember_node` | Firestore; written only after a decision; survives restarts. |
| Guardrail G2 | Publish gate | `src/security/approval_gate.py` (L19-L28) | `require_approval` | No publish without an approval for this run and this exact report. |
| Guardrail G3 | Quarantine of untrusted text | `src/security/quarantine.py` (L81-L106, L119-L145) | `validate`, `quarantine_node` | A tool-less reader fills a form that code validates. |
| Guardrail G4 | Number check on report text | `src/security/claim_check.py` (L34-L50) | `check` | Model-written numbers must appear in code-written facts. |
| Guardrail G5 | Limits and budgets | `src/security/limits.py` (L56-L108, L111-L148)<br>`src/llm.py` (L81-L89) | `Gate`, `BodyLimit`, `over_budget` | Concurrency, start limits, body limits, wrong passwords, per-run budgets. |
| Guardrail G6 | Memory write policy | `src/memory/cases.py` (L61-L71, L38-L58) | `is_valid`, `case_record` | Fixed words and numbers only; checked again when read. |
| Guardrail G7 | Input validation and response hygiene | `src/security/validation.py` (L12-L14, L17-L32)<br>`main.py` (L101-L213) | `Investigate`, `Decision`, `create_app` | Exact request shapes, one error shape, security headers. |
| Guardrail: tool boundary | Read-only database, fixed menu of checks, reviewer password | `src/tools/common.py` (L51-L58)<br>`src/tools/__init__.py` (L74-L84)<br>`main.py` (L119-L130) | `open_readonly`, `run_tool`, `password_refusal` | Writes and file access refused by the database connection; a model can request only declared tools and arguments; the password is compared in constant time. |
| Adversarial Evals | Six real prompt-injection attacks; guardrail attacks | `evals/run_adversarial.py` (L158-L203)<br>`evals/adversarial_logs.json` (L2)<br>`scripts/guardrails.py` (L134-L234) | `run_version`, `web_checks` | Attack text, injection point, real traces, mitigation and label for each. |
| Evaluation Harness | Runs, scoring, metrics, freeze, data | `evals/harness.py` (L132-L156)<br>`evals/scoring.py` (L13-L27)<br>`evals/metrics.py` (L195-L230)<br>`evals/freeze.py` (L64-L88)<br>`evals/generate_experiments.py` (L79-L103) | `run_batch`, `score_verdict`, `report`, `final`, `build_database` | One saved record per run; every report number is computed from them. |
| Deployment / Persistence | Cloud Run, Firestore, Secret Manager, configuration | `Dockerfile` (L2)<br>`.dockerignore` (L2)<br>`.gcloudignore` (L2)<br>`requirements.txt` (L30)<br>`.env.example` (L5)<br>`README.md` (L180)<br>`main.py` (L50-L64)<br>`src/memory/store.py` (L13-L82) | `_real_services`, `DurableFirestoreStore` | The Cloud Run settings (one instance, secrets, memory) are the commands in the README section 'Deploying to Cloud Run', not a config file; non-root image, allowlisted upload; all lasting state in Firestore. |
<!-- MAP:END -->

## Layout

```
main.py             web API and pages; src/agent/ the graph and its steps; src/security/ guardrails
src/tools/          deterministic checks; src/memory/ Firestore store; src/review.py decisions
web/                start page and approval page; scripts/ guardrail script, secret scan, code map
evals/              generator, harness, scorers, attack runner and records; tests/ 19 tests
evaluation_report.md        results, attacks, failure modes, cost
technical_presentation.pdf  the slides (source: docs/deck.html)
SECURITY_AUDIT.md           threats, guardrails, attacks, what was not tested
docs/                       slides source, independent test passes, evidence/ (saved output of free checks)
```

## Limits worth knowing

The model resisted every injection attack even before the mitigations, so the evidence for the
mitigations is structural (the code passes the planted text to no agent call). The planted text did change which check ran first in A1, A5 and A6 (evaluation report, section 4, column "Influence observed"). "one" and "two" written as words
are not checked by the number check. Wrong passwords are limited but guessing is not slowed, so the password must be long and random. The check for lost records sends many genuine
improvements to a person, and a loss that hits only the measured event type can still pass as a real
difference (evaluation report, section 2.7).  Everything not
tested is listed in [`SECURITY_AUDIT.md`](SECURITY_AUDIT.md) section 7.
