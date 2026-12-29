"""The flowchart: which step runs next is decided from the state."""
import logging
import uuid
from collections.abc import Callable
from functools import partial

from langgraph.graph import END, START, StateGraph

from src import config
from src.agent import rules
from src.agent.approval import approval_interrupt, publish_node, submit_review_node
from src.agent.judge import judge_node
from src.agent.planner import plan_node, verify_revise_node
from src.agent.recall import recall_node, remember_node
from src.agent.report import plain_report, report_node
from src.agent.state import GraphState
from src.agent.tester import intake_node, test_node
from src.llm import OpenAILLM, new_budget
from src.security.quarantine import quarantine_node

log = logging.getLogger(__name__)


def _guarded(name: str, node: Callable[[GraphState], dict]) -> Callable[[GraphState], dict]:
    """A step that crashes ends the run with a recorded error, not a silent failure."""

    def run(state: GraphState) -> dict:
        try:
            return node(state)
        except Exception as e:  # not for the approval step: LangGraph pauses by raising
            log.error("step %s failed: %s", name, type(e).__name__)
            verdict = state.get("verdict") or rules.stopped("an internal error", state.get("evidence", []))
            update = {"status": "error", "verdict": verdict, "next_action": None,
                      "events": [{"type": "error", "kind": "internal", "step": name}]}
            if name == "draft_report":
                try:
                    update["report"] = plain_report({**state, "verdict": verdict})
                except Exception as again:  # the fallback itself failed: say only what is certain
                    log.error("fallback report failed: %s", type(again).__name__)
                    update["report"] = "The report could not be written. Nothing was published."
            return update

    return run


def _add_approval(graph: StateGraph, store, base_url: str) -> None:
    graph.add_node("submit_review", _guarded(
        "submit_review", partial(submit_review_node, records=store, base_url=base_url)))
    # Not guarded: LangGraph pauses by raising, and a failed publish must stay retryable.
    graph.add_node("human_approval", approval_interrupt)
    graph.add_node("publish", partial(publish_node, records=store))
    graph.add_node("write_memory", _guarded("write_memory", partial(remember_node, records=store)))
    # Only a finished investigation can be reviewed. Stopped runs publish nothing.
    graph.add_conditional_edges(
        "draft_report", lambda s: "submit_review" if s.get("status") == "concluded" else END,
        ["submit_review", END])
    graph.add_conditional_edges(
        "submit_review",
        lambda s: "human_approval" if s.get("status") == "awaiting_approval" else END,
        ["human_approval", END])
    graph.add_edge("human_approval", "publish")
    graph.add_conditional_edges(
        "publish", lambda s: "write_memory" if s.get("status") == "published" else END,
        ["write_memory", END])
    graph.add_edge("write_memory", END)


def build_graph(llm: OpenAILLM, checkpointer=None, store=None,
                base_url: str = "http://localhost:8080"):
    """Without a `store` (command line, evaluation) there is no approval step and no memory:
    the run ends at the draft report and nothing is published. `base_url` is where reviewers
    reach this service; the web app always passes the configured one."""
    graph = StateGraph(GraphState)
    for name, node in (("intake", intake_node), ("quarantine", partial(quarantine_node, llm=llm)),
                       ("plan", partial(plan_node, llm=llm)),
                       ("test_hypothesis", test_node),
                       ("verify_revise", partial(verify_revise_node, llm=llm)),
                       ("draft_report", partial(report_node, llm=llm)),
                       ("judge", partial(judge_node, llm=llm)),
                       ("recall_memory", partial(recall_node, records=store))):
        graph.add_node(name, _guarded(name, node))
    graph.add_edge(START, "intake")
    # Each route looks only at the state: a verdict ends the investigation, an action runs.
    for step, following in (("intake", "quarantine"), ("quarantine", "recall_memory")):
        graph.add_conditional_edges(
            step, lambda s, n=following: "draft_report" if s.get("verdict") else n,
            ["draft_report", following])
    graph.add_edge("recall_memory", "plan")
    graph.add_conditional_edges(
        "plan", lambda s: "draft_report" if s.get("verdict") else "test_hypothesis",
        ["draft_report", "test_hypothesis"])
    # No verdict and no next check: the investigator has finished, so the judge decides.
    graph.add_conditional_edges(
        "verify_revise", lambda s: "draft_report" if s.get("verdict") else
        "test_hypothesis" if s.get("next_action") else "judge",
        ["draft_report", "test_hypothesis", "judge"])
    # The judge decides, or sends the investigator back for a check it needs.
    graph.add_conditional_edges(
        "judge", lambda s: "draft_report" if s.get("verdict") else "verify_revise",
        ["draft_report", "verify_revise"])
    graph.add_conditional_edges(
        "test_hypothesis", lambda s: "draft_report" if s.get("verdict") else "verify_revise",
        ["draft_report", "verify_revise"])
    if store is None:
        graph.add_edge("draft_report", END)
    else:
        _add_approval(graph, store, base_url)
    return graph.compile(checkpointer=checkpointer)


def start_state(experiment_id: str) -> GraphState:
    return {"run_id": uuid.uuid4().hex, "experiment_id": experiment_id, "status": "running",
            "verdict": None, "budget": new_budget(), "events": []}


def run_config(run_id: str) -> dict:
    # LangGraph's default step limit is in the thousands, so set our own.
    return {"configurable": {"thread_id": run_id},
            # two steps per check or claim test, plus judge send-backs and the fixed steps
            "recursion_limit": 2 * config.MAX_CHECKS + 2 * config.MAX_REJECTIONS + 24}
