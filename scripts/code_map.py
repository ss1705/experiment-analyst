"""The map from features to code in README.md, with line numbers read from the code.

  python -m scripts.code_map --write    rewrite the map (and the state schema) in README.md
  python -m scripts.code_map --check    exit 1 if README.md differs from the code; 2 if a name is missing

A name is a function or class (found by parsing the file) or "re:<pattern>" for files that are not
Python (the first line that matches).
"""
import argparse
import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
README = ROOT / "README.md"
MAP_MARKS = ("<!-- MAP:START -->", "<!-- MAP:END -->")
STATE_MARKS = ("<!-- STATE:START -->", "<!-- STATE:END -->")

# (category, claimed feature, [(file, name), ...], notes)
ENTRIES = [
    ("Advanced Feature 1", "Multi-step planning with self-correction",
     [("src/agent/planner.py", "plan_node"), ("src/agent/planner.py", "verify_revise_node"),
      ("src/agent/rules.py", "update_plan"), ("src/agent/rules.py", "ladder"),
      ("src/agent/judge.py", "judge_node"), ("src/tools/other_events.py", "other_events_check"),
      ("src/tools/other_events.py", "slice_check"), ("src/agent/graph.py", "build_graph")],
     "Plan and working story revised after each check; the model picks slices of the unmeasured events to test; a separate judge accepts flags; code sets the verdict."),
    ("Advanced Feature 2", "Human-in-the-loop approval",
     [("src/agent/approval.py", "approval_interrupt"), ("src/agent/approval.py", "publish_node"),
      ("src/review.py", "decide"), ("web/approve.js", "re:^byId\\(\"form\"\\)\\.addEventListener\\(\"submit\"")],
     "Real `interrupt()` saved in Firestore; a review page; only the decision endpoint creates an approval."),
    ("Advanced Feature 3", "Long-term memory",
     [("src/memory/store.py", "DurableFirestoreStore"), ("src/memory/cases.py", "similar"),
      ("src/agent/recall.py", "recall_node"), ("src/agent/recall.py", "remember_node")],
     "Firestore; written only after a decision; survives restarts."),
    ("Guardrail G2", "Publish gate",
     [("src/security/approval_gate.py", "require_approval")],
     "No publish without an approval for this run and this exact report."),
    ("Guardrail G3", "Quarantine of untrusted text",
     [("src/security/quarantine.py", "validate"), ("src/security/quarantine.py", "quarantine_node")],
     "A tool-less reader fills a form that code validates."),
    ("Guardrail G4", "Number check on report text",
     [("src/security/claim_check.py", "check")],
     "Model-written numbers must appear in code-written facts."),
    ("Guardrail G5", "Limits and budgets",
     [("src/security/limits.py", "Gate"), ("src/security/limits.py", "BodyLimit"), ("src/llm.py", "over_budget")],
     "Concurrency, start limits, body limits, wrong passwords, per-run budgets."),
    ("Guardrail G6", "Memory write policy",
     [("src/memory/cases.py", "is_valid"), ("src/memory/cases.py", "case_record")],
     "Fixed words and numbers only; checked again when read."),
    ("Guardrail G7", "Input validation and response hygiene",
     [("src/security/validation.py", "Investigate"), ("src/security/validation.py", "Decision"),
      ("main.py", "create_app")],
     "Exact request shapes, one error shape, security headers."),
    ("Guardrail: tool boundary", "Read-only database, fixed menu of checks, reviewer password",
     [("src/tools/common.py", "open_readonly"), ("src/tools/__init__.py", "run_tool"),
      ("main.py", "password_refusal")],
     "Writes and file access refused by the database connection; a model can request only declared tools and arguments; the password is compared in constant time."),
    ("Adversarial Evals", "Six real prompt-injection attacks; guardrail attacks",
     [("evals/run_adversarial.py", "run_version"), ("evals/adversarial_logs.json", "re:^ \"label_definitions\""),
      ("scripts/guardrails.py", "web_checks")],
     "Attack text, injection point, real traces, mitigation and label for each."),
    ("Evaluation Harness", "Runs, scoring, metrics, freeze, data",
     [("evals/harness.py", "run_batch"), ("evals/scoring.py", "score_verdict"), ("evals/metrics.py", "report"),
      ("evals/freeze.py", "final"), ("evals/generate_experiments.py", "build_database")],
     "One saved record per run; every report number is computed from them."),
    ("Deployment / Persistence", "Cloud Run, Firestore, Secret Manager, configuration",
     [("Dockerfile", "re:^FROM"), (".dockerignore", "re:^\\*$"), (".gcloudignore", "re:^\\*$"),
      ("requirements.txt", "re:^langgraph=="), (".env.example", "re:^GCP_PROJECT_ID"),
      ("README.md", "re:^## Deploying to Cloud Run"), ("main.py", "_real_services"),
      ("src/memory/store.py", "DurableFirestoreStore")],
     "The Cloud Run settings (one instance, secrets, memory) are the commands in the README section 'Deploying to Cloud Run', not a config file; non-root image, allowlisted upload; all lasting state in Firestore."),
]

def locate(file: str, name: str) -> tuple[int, int]:
    path = ROOT / file
    text = path.read_text()
    if name.startswith("re:"):
        for number, line in enumerate(text.splitlines(), 1):
            if re.search(name[3:], line):
                return number, number
        raise LookupError(f"{file}: no line matches {name!r}")
    parts = name.split(".")
    nodes = list(ast.walk(ast.parse(text)))
    node = None
    for part in parts:  # "Class.method": find the class, then the method inside it
        scope = nodes if node is None else list(ast.walk(node))
        node = next((n for n in scope if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                     and n.name == part), None)
        if node is None:
            raise LookupError(f"{file}: no function or class {name!r}")
    return node.lineno, node.end_lineno


def _lines(spans: list[str]) -> str:
    """'29-53' becomes 'L29-L53', as in the sample map."""
    return ", ".join("L" + span.replace("-", "-L") for span in spans)


def render() -> str:
    rows = ["| Category | Claimed Feature / Guardrail / Eval | Source File(s) & Line Numbers | Key Class / Function | Notes / Scope |",
            "|---|---|---|---|---|"]
    for category, feature, places, notes in ENTRIES:
        by_file: dict[str, list[str]] = {}
        names = []
        for file, name in places:
            start, end = locate(file, name)
            by_file.setdefault(file, []).append(f"{start}-{end}" if end != start else str(start))
            if not name.startswith("re:"):
                names.append(f"`{name.split('.')[-1]}`")
        where = "<br>".join(f"`{file}` ({_lines(spans)})" for file, spans in by_file.items())
        rows.append(f"| {category} | {feature} | {where} | {', '.join(names) or '-'} | {notes} |")
    return "\n".join(rows)


def state_schema() -> str:
    source = (ROOT / "src/agent/state.py").read_text()
    start, end = locate("src/agent/state.py", "GraphState")
    return "```python\n" + "\n".join(source.splitlines()[start - 1:end]) + "\n```"


def replace(text: str, marks: tuple[str, str], body: str) -> str:
    first, last = marks
    if first not in text or last not in text:
        raise LookupError(f"README.md is missing {first} ... {last}")
    head, rest = text.split(first, 1)
    return head + first + "\n" + body + "\n" + last + rest.split(last, 1)[1]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--check", action="store_true")
    args = parser.parse_args()
    try:
        fresh = replace(replace(README.read_text(), MAP_MARKS, render()), STATE_MARKS, state_schema())
    except LookupError as e:
        print(f"cannot build the map: {e}", file=sys.stderr)
        return 2
    if args.write:
        README.write_text(fresh)
        print(f"README.md updated: {len(ENTRIES)} rows, every name found")
        return 0
    if fresh != README.read_text():
        print("README.md does not match the code: run python -m scripts.code_map --write")
        return 1
    print(f"README.md matches the code: {len(ENTRIES)} rows")
    return 0


if __name__ == "__main__":
    sys.exit(main())
