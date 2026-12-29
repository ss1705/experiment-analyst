import json
import tempfile
import unittest
from unittest import mock

from src import config
from src.agent import rules, trace_view
from src.agent.graph import build_graph, run_config, start_state
from src.llm import Reply
from tests.test_tools import paradox_db


class StubbornModel:
    """A fake model that finishes too early and repeats itself, with a judge that claims what no
    check supports, then a problem whose corrected estimate was never run."""

    def __init__(self):
        self.turns, self.verdicts = iter(range(1000)), iter(range(1000))

    def call(self, system, user, functions, force=None):
        if force == "submit_plan":
            return Reply("submit_plan", {"items": [{"cause": "srm", "why": "x"}]}, 1, 1)
        if force == "conclude":
            causes = ["srm"] if next(self.verdicts) == 0 else []
            return Reply("conclude", {"causes": causes, "confidence": "high", "reasons": [],
                                      "summary": "fine"}, 1, 1)
        if force:
            return Reply(force, {"report": "r"}, 1, 1)
        turn = next(self.turns)
        if turn == 0:
            return Reply("finish", {"why": "early"}, 1, 1)  # not offered yet
        if turn == 1:
            return Reply("srm_check", {"why": "again"}, 1, 1)  # the plan already ran it: a repeat
        done = {e["tool"] for e in json.loads(user)["evidence"]}
        for name in ("srm_check", "logging_check", "segment_breakdown", "novelty_check"):
            if name not in done:
                return Reply(name, {"why": "next"}, 1, 1)
        return Reply("finish", {"why": "done"}, 1, 1)


class AgentRulesTest(unittest.TestCase):
    def test_unsupported_conclusions_are_blocked_and_loops_end_with_no_claim(self):
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(config, "DB_PATH", paradox_db(folder)):
            state = start_state("exp_0001")
            final = build_graph(StubbornModel()).invoke(state, run_config(state["run_id"]))
        blocks = [e["guard"] for e in final["events"] if e["type"] == "guardrail_block"]
        for guard in ("not_offered", "repeat_check", "conclusion_rules"):
            self.assertIn(guard, blocks)
        # The unflagged claim was refused and the judge asked again; its flags are all doubted.
        self.assertEqual((final["status"], final["verdict"]["labels"], final["verdict"]["trust"]),
                         ("concluded", [], "inconclusive"))
        self.assertEqual([e["accepted"] for e in final["events"] if e["type"] == "judge"], [[]])
        # The same events, in plain words: no setting names, no raw lists, code's refusals tagged.
        said = trace_view.steps(final["events"])
        for line in ("Checked: Is the event log sound? \u2014 no problem found.",
                     "Guardrail: the agent asked to repeat a check that had already run; code "
                     "refused it.",
                     "Guardrail: code rejected the judge's answer because the check results did "
                     "not support it, and asked again."):
            self.assertIn(line, said)
        self.assertTrue(any(l.startswith("Changed its view: still \u201cheadline in doubt\u201d, but "
                                         "the problems it suspects are now") for l in said))
        self.assertTrue(any(l.startswith("Guardrail: the separate judge") and "counted no problem; "
                            "doubted, so not counted:" in l for l in said))
        self.assertFalse([l for l in said if any(w in l for w in ("{", "[", "=", "BLOCKED", "_"))])

        # A judge that accepts a fixable problem sends the investigator back for its estimate;
        # an investigator that will not run it ends the run with no claim, within bounds.
        class NeverCorrects(StubbornModel):
            def call(self, system, user, functions, force=None):
                if force == "conclude":
                    cite = next((e["n"] for e in json.loads(user)["evidence"]
                                 if "adjust" in e["options"]), None)
                    return Reply("conclude", {"causes": ["simpson"], "confidence": "low",
                                              "reasons": [], "summary": "s",
                                              "corrected_estimate_evidence": cite}, 1, 1)
                return super().call(system, user, functions, force)

        class Corrects(NeverCorrects):
            def call(self, system, user, functions, force=None):
                if not force and "could not decide" in user and "adjust" not in str(
                        [e["options"] for e in json.loads(user)["evidence"]]):
                    assert "finish" not in [f["name"] for f in functions]
                    return Reply("effect_estimate", {"adjust": "user_mix", "why": "judge"}, 1, 1)
                return super().call(system, user, functions, force)

        class Unsupported(StubbornModel):
            def call(self, system, user, functions, force=None):
                if force == "conclude":
                    return Reply("conclude", {"causes": ["srm"], "confidence": "high",
                                              "reasons": [], "summary": "s"}, 1, 1)
                return super().call(system, user, functions, force)

        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(config, "DB_PATH", paradox_db(folder)):
            state = start_state("exp_0001")
            out = build_graph(Unsupported()).invoke(state, run_config(state["run_id"]))
        self.assertEqual((out["status"], out["verdict"]["labels"]), ("no_conclusion", []))
        self.assertEqual(sum(e.get("guard") == "conclusion_rules" for e in out["events"]),
                         config.MAX_REJECTIONS + 1)  # the judge is not asked for ever

        for model, status, labels in ((NeverCorrects(), "no_conclusion", []),
                                      (Corrects(), "concluded", ["simpson"])):
            with tempfile.TemporaryDirectory() as folder, \
                    mock.patch.object(config, "DB_PATH", paradox_db(folder)):
                state = start_state("exp_0001")
                out = build_graph(model).invoke(state, run_config(state["run_id"]))
            self.assertLessEqual(out["budget"]["llm_calls"], config.MAX_LLM_CALLS)
            self.assertEqual((out["status"], out["verdict"]["labels"]), (status, labels))
            said = trace_view.steps(out["events"])
            self.assertIn("The judge needed one more check before it could decide, so the agent "
                          "was asked to run it.", said)
            self.assertEqual("Added a second look: Is the new design higher? (like with like)."
                             in said, status == "concluded")
        self.assertTrue(final["report"])

        def item(tool, flags=(), **options):
            return {"tool": tool, "options": options, "why": "",
                    "result": {"status": "ok", "flags": list(flags), "numbers": {}}}

        failed = item("srm_check") | {"result": {"status": "error", "flags": [], "numbers": {}}}
        self.assertFalse(rules.is_repeat("srm_check", {}, [failed]))  # one retry after an error
        self.assertTrue(rules.is_repeat("srm_check", {}, [failed, failed]))
        self.assertTrue(rules.is_repeat("srm_check", {}, [item("srm_check")]))
        self.assertFalse(rules.is_repeat("effect_estimate", {"data": "cleaned"}, [item("effect_estimate")]))

        def refusal(causes, estimate=None):
            return rules.check_conclusion({"causes": causes, "confidence": "low",
                                           "corrected_estimate_evidence": estimate}, evidence)

        evidence = [item("effect_estimate"), item("logging_check", ["logging_anomaly"])]
        self.assertIn("not yet run", refusal(["logging_bug"]))
        evidence += [item("srm_check"), item("segment_breakdown"),
                     item("novelty_check", ["novelty_detected"])]
        both = ["logging_bug", "novelty"]
        self.assertIn("first run effect_estimate", refusal(both))
        evidence += [item("effect_estimate", data="cleaned"),
                     item("effect_estimate", data="cleaned", days="later")]
        self.assertIn("must be one of [6]", refusal(both, 5))
        self.assertIsNone(refusal(both, 6))
        self.assertIsNone(refusal([]))  # doubted flags can be left out; the ladder decides
        self.assertIn("a cause needs a flag", refusal(["srm"]))
        evidence.append(item("effect_estimate", data="cleaned", days="later", adjust="user_mix"))
        self.assertIn("must be one of [6]", refusal(both, 7))  # an extra correction

        # A check on another metric or on filtered data does not count as having looked.
        evidence = [item("effect_estimate"), item("srm_check"), item("logging_check"),
                    item("segment_breakdown", days="later"),
                    item("novelty_check", metric="streams_per_user")]
        self.assertEqual(rules.not_run(evidence), ["simpson", "novelty"])

    def test_check_limit_holds_against_a_model_that_never_stops(self):
        new_checks = iter({"data": d, "days": t, "adjust": a, "by": b} for d in ("raw", "cleaned")
                          for t in ("all", "later") for a in ("none", "user_mix")
                          for b in ("platform", "user_tenure"))

        class Endless(StubbornModel):
            def call(self, system, user, functions, force=None):
                if force:
                    return super().call(system, user, functions, force)
                return Reply("effect_estimate", {**next(new_checks, {}), "why": "more"}, 1, 1)

        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(config, "DB_PATH", paradox_db(folder)):
            state = start_state("exp_0001")
            final = build_graph(Endless()).invoke(state, run_config(state["run_id"]))
        self.assertLessEqual(final["budget"]["checks"], config.MAX_CHECKS)
        self.assertEqual((final["status"], final["verdict"]["labels"]), ("no_conclusion", []))


if __name__ == "__main__":
    unittest.main()
