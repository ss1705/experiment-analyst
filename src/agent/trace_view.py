"""What the agent actually did, in plain words, from its trace.

One set of sentences serves the review page's list of steps and the start page's live feed. A line
that starts with "Guardrail: " is code stopping or checking something; the pages tag it.
"""
import time

from src.agent.explain import CAUSE_NAMES, QUESTIONS, option_phrase

GUARDRAIL = "Guardrail: "
BLOCKED = {  # code refused something the agent asked for
    "not_offered": "the agent asked for something not available at that point; code refused it",
    "repeat_check": "the agent asked to repeat a check that had already run; code refused it",
    "unknown_argument": "the agent passed a setting that does not exist; code ignored it",
    "not_enough_data": "there was not enough data for any check, so the run stopped",
    "users_in_both_arms": "the same users appear in both groups, so the run stopped",
    "memory_policy": "a case was not saved to memory because it broke the memory rules",
    "publish_gate": "publishing was refused"}


def _causes(names: list[str]) -> str:
    return ", ".join(CAUSE_NAMES[c].lower() for c in names)


def _story(e: dict) -> str:
    before, after = e["before"], e["after"]
    suspected = _causes(after["problems"])
    if e["cause"] == "other_events_check":
        return ("Changed its view before planning: the events this test does not measure also differ "
                f"between the groups, so now “{after['assessment']}”.")
    if before["assessment"] != after["assessment"]:
        return (f"Changed its view: from “{before['assessment']}” to “{after['assessment']}”"
                + (f" ({suspected})" if suspected else "") + ".")
    return (f"Changed its view: still “{after['assessment']}”, but the problems it suspects are now "
            f"{suspected or 'none'} (before: {_causes(before['problems']) or 'none'}).")


def _judge(e: dict) -> str:
    real = [c for c in e["accepted"] if c != "genuine"]
    verdict = (f"agreed that {_causes(real)} is real" if real
               else "counted no problem" if e["doubted"] else "found nothing wrong")
    doubted = f"; doubted, so not counted: {_causes(e['doubted'])}" if e["doubted"] else ""
    return (GUARDRAIL + "the separate judge (it saw the check results only: no notes, no past "
            f"cases) {verdict}{doubted}.")


def _blocked(e: dict) -> str:
    if e["guard"] == "conclusion_rules":
        if e.get("sent_back"):
            return "The judge needed one more check before it could decide, so the agent was asked to run it."
        return GUARDRAIL + ("code rejected the judge's answer because the check results did not "
                            "support it, and asked again.")
    return GUARDRAIL + BLOCKED.get(e["guard"], e["guard"].replace("_", " ")) + "."


def lines(e: dict) -> list[str]:
    """The sentences for one trace event (often none)."""
    kind = e["type"]
    if kind == "memory_read":
        found = ", ".join(c["experiment"] for c in e["similar"]) or "none"
        out = [f"Looked in memory for similar past cases: {found}."]
        if e.get("same_experiment_skipped"):
            out.append(f"Left out {e['same_experiment_skipped']} earlier review(s) of this same "
                       "experiment, so it is judged afresh.")
        return out
    if kind == "quarantine":
        return [GUARDRAIL + f"a separate reader with no tools read the description and "
                f"{e['notes_read']} note(s). The agent was given only a checked form with "
                f"{len(e['claims'])} claim(s)."]
    if kind == "quarantine_unavailable":
        return [GUARDRAIL + "the experiment's text could not be processed. The agent was given "
                "nothing from it."]
    if kind == "number_check":
        return [GUARDRAIL + ("number check passed: every number and citation in the AI's text "
                             "appears in the facts written by code." if e["checked"] else
                             "number check passed: the AI's text uses no numbers or citations.")]
    if kind == "guardrail_block" and e["guard"] == "number_check":
        return [GUARDRAIL + f"the AI's text was removed. It used {', '.join(e['unsupported'])}, "
                "not found in the facts written by code."]
    if kind == "judge":
        return [_judge(e)]
    if kind == "plan":
        return ["Planned what to check, in order: " + _causes(e["order"]) + "."]
    if kind == "evidence" and e.get("headline"):
        return ["Opened the experiment and read its facts."] if e["tool"] == "describe_experiment" else []
    if kind == "evidence" and e["tool"] == "note_check":
        return [f"Tested note claim {e['options']['claim']} against the data \u2014 {e['answer'].lower()}."]
    if kind == "evidence":
        return [f"Checked: {QUESTIONS.get(e['tool'], e['tool'])}{option_phrase(e.get('options', {}))}"
                f" \u2014 {e.get('answer', e['status']).lower()}."]
    if kind == "revision" and e["kind"] == "story":
        return [_story(e)]
    if kind == "revision":
        return [f"Added a second look: {QUESTIONS.get(e['added'], e['added'])}"
                f"{option_phrase(e['options'])}."]
    if kind == "guardrail_block" and e["guard"] == "instructions_in_notes":
        return [GUARDRAIL + e["message"]]
    if kind == "guardrail_block" and e["guard"] == "quarantine_rejected":
        return [GUARDRAIL + f"code rejected part of the reader's form (claim {e['claim']}, "
                f"{e['field']}: {e['reason']}). It was discarded."]
    if kind == "guardrail_block":
        return [_blocked(e)]
    if kind in ("memory_unavailable", "error"):
        return [f"Problem during the run: {kind.replace('_', ' ')}."]
    return []


def steps(events: list[dict]) -> list[str]:
    """What the agent actually did, in order."""
    return [line for e in events for line in lines(e)]


def effort(budget: dict, checks: int) -> str:
    return (f"{checks} checks on the data, {budget['llm_calls']} AI calls, "
            f"{budget['tokens_in'] + budget['tokens_out']:,} tokens, "
            f"{time.time() - budget['started']:.0f} seconds")
