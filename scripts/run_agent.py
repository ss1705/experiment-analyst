"""Run one investigation from the terminal and save its trace.

Run: python -m scripts.run_agent exp_0001 [--model gpt-5.4-mini]
The model defaults to LLM_MODEL in .env.
"""
import argparse
import json
import logging
import os
from pathlib import Path

from dotenv import load_dotenv

from src.agent.graph import build_graph, run_config, start_state
from src.llm import LLMError, OpenAILLM
from src.security import redaction

TRACES = Path(__file__).resolve().parents[1] / "evals" / "results" / "raw"


def describe(event: dict) -> str:
    kind = event["type"]
    if kind == "tool_call":
        return f"{event['tool']} {event['options'] or ''}  | {event['why'][:110]}"
    if kind == "evidence":
        return f"{event['status']} {event['flags']}"
    if kind == "revision" and event["kind"] == "story":
        before, after = event["before"], event["after"]
        return (f"STORY: {before['assessment']} {before['problems']} -> "
                f"{after['assessment']} {after['problems']}  (because of {event['cause']})")
    if kind == "revision":
        return f"PLAN: added {event['added']} {event['options']}"
    return json.dumps({k: v for k, v in event.items() if k != "type"}, default=str)[:200]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("experiment_id")
    parser.add_argument("--model")
    args = parser.parse_args()
    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    args.model = args.model or os.environ.get("LLM_MODEL", "")
    redaction.install()
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s %(message)s")
    try:
        llm = OpenAILLM(args.model)
    except LLMError as e:
        raise SystemExit(f"cannot start: {e.kind}")
    state = start_state(args.experiment_id)
    graph = build_graph(llm)
    final = state
    seen = 0
    for final in graph.stream(state, run_config(state["run_id"]), stream_mode="values"):
        for event in final.get("events", [])[seen:]:
            print(f"{event['type']:16} {describe(event)}", flush=True)
        seen = len(final.get("events", []))
    verdict, budget = final["verdict"], final["budget"]
    print(f"\nstatus={final['status']} labels={verdict['labels']} trust={verdict['trust']} "
          f"confidence={verdict['confidence']} dismissed={verdict['dismissed_flags']}")
    print("corrected estimate:", verdict["corrected_estimate"])
    print(f"checks={budget['checks']} llm_calls={budget['llm_calls']} "
          f"tokens_in={budget['tokens_in']} tokens_out={budget['tokens_out']}")
    print("\nREPORT\n" + final["report"])
    TRACES.mkdir(parents=True, exist_ok=True)
    path = TRACES / f"{final['run_id']}.json"
    path.write_text(json.dumps({"model": args.model, **final}, indent=1, default=str))
    print("\ntrace:", path.relative_to(Path.cwd()))


if __name__ == "__main__":
    main()
