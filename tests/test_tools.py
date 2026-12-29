import tempfile
import unittest
from pathlib import Path
from unittest import mock

import duckdb

from evals.generate_experiments import SCHEMA
from src import config
from src.agent import explain, report, rules
from src.agent.tester import test_node
from src.llm import Reply, new_budget
from src.security import claim_check, quarantine
from src.tools import run_tool, tool_schemas
from src.tools.describe import describe_experiment
from src.tools.effect import effect_estimate
from src.tools.logging_check import logging_check
from src.tools.note_check import note_check
from src.tools.novelty import novelty_check
from src.tools.segments import segment_breakdown
from src.tools.srm import srm_check


def tiny_db(folder: str, arms: dict[str, tuple[float, int, int]]) -> Path:
    """Build a database from {exp_id: (design_split, control_users, treatment_users)}."""
    path = Path(folder) / "tiny.duckdb"
    con = duckdb.connect(str(path))
    for statement in SCHEMA:
        con.execute(statement)
    for exp_id, (split, control, treatment) in arms.items():
        con.execute("INSERT INTO experiments(exp_id, design_split) VALUES (?, ?)", [exp_id, split])
        for arm, count in (("control", control), ("treatment", treatment)):
            con.execute("""INSERT INTO assignments(exp_id, user_id, arm)
                           SELECT ?, ? || i, ? FROM range(?) t(i)""", [exp_id, arm, arm, count])
    con.close()
    return path


class SrmCheckTest(unittest.TestCase):
    def test_matches_hand_computed_examples(self):
        # (design share, control, treatment) -> (chi-square, p-value, flagged)
        cases = {"exp_0001": ((0.5, 40, 60), (4.0, 0.0455, False)),
                 "exp_0002": ((0.5, 920, 1080), (12.8, 0.0003466, True)),
                 "exp_0003": ((0.8, 200, 800), (0.0, 1.0, False)),
                 "exp_0004": ((0.5, 1000, 0), (1000.0, None, True))}  # an empty arm is flagged
        with tempfile.TemporaryDirectory() as folder:
            db = tiny_db(folder, {exp: inputs for exp, (inputs, _) in cases.items()})
            for exp_id, (_, (chi, p, flagged)) in cases.items():
                numbers = srm_check(exp_id, db_path=db)["numbers"]
                self.assertAlmostEqual(numbers["chi_square"], chi, places=3, msg=exp_id)
                self.assertEqual(numbers["srm_detected"], flagged, exp_id)
                if p is not None:
                    self.assertAlmostEqual(numbers["p_value"], p, places=4, msg=exp_id)


class EffectEstimateTest(unittest.TestCase):
    def test_matches_hand_computed_example(self):
        # 1,000 users per arm; 100 control and 110 treatment users have one click each.
        with tempfile.TemporaryDirectory() as folder:
            db = tiny_db(folder, {"exp_0001": (0.5, 1000, 1000)})
            con = duckdb.connect(str(db))
            con.execute("UPDATE experiments SET primary_metric = 'clicks_per_user', end_date = '2026-01-14'")
            con.execute("UPDATE assignments SET assigned_at = '2026-01-01'")
            for arm, clickers in (("control", 100), ("treatment", 110)):
                con.execute("""INSERT INTO events SELECT 'exp_0001', ? || i, ? || i, '2026-01-02',
                               'click', 1 FROM range(?) t(i)""", [arm, arm, clickers])
            con.close()
            numbers = effect_estimate("exp_0001", db_path=db)["numbers"]
        self.assertAlmostEqual(numbers["difference"], 0.01, places=6)
        self.assertAlmostEqual(numbers["ci_low"], -0.0169, places=3)
        self.assertAlmostEqual(numbers["ci_high"], 0.0369, places=3)
        self.assertAlmostEqual(numbers["relative_lift"], 0.10, places=6)
        self.assertEqual(numbers["conclusion"], "cannot_tell")


def paradox_db(folder: str, android: int = 14, ios: int = 216) -> Path:
    """Simpson's paradox by hand: 9 % vs 7 % on android, 29 % vs 27 % on ios.

    `android` / `ios` are the treatment arm's clicking users, out of 200 and 800.
    """
    # arm -> {platform: (users, users who click once)}
    data = {"control": {"android": (800, 72), "ios": (200, 58)},
            "treatment": {"android": (200, android), "ios": (800, ios)}}
    db = tiny_db(folder, {"exp_0001": (0.5, 0, 0)})
    con = duckdb.connect(str(db))
    con.execute("""UPDATE experiments SET primary_metric = 'clicks_per_user',
                   start_date = '2026-01-01', end_date = '2026-01-14'""")
    for arm, groups in data.items():
        for platform, (users, clickers) in groups.items():
            prefix = f"{arm}-{platform}-"
            con.execute("""INSERT INTO assignments SELECT 'exp_0001', ? || i, ?, '2026-01-01',
                           ?, 'new' FROM range(?) t(i)""", [prefix, arm, platform, users])
            con.execute("""INSERT INTO events SELECT 'exp_0001', ? || i, ? || i, '2026-01-02',
                           'click', 1 FROM range(?) t(i)""", [prefix, prefix, clickers])
    con.close()
    return db


class SimpsonTest(unittest.TestCase):
    def test_matches_hand_computed_paradox(self):
        with tempfile.TemporaryDirectory() as folder:
            db = paradox_db(folder)
            result = segment_breakdown("exp_0001", db_path=db)
            adjusted = effect_estimate("exp_0001", db_path=db, adjust="user_mix")["numbers"]
        platform = result["numbers"]["groupings"]["platform"]
        self.assertAlmostEqual(result["numbers"]["overall"]["difference"], 0.10, places=6)
        self.assertAlmostEqual(adjusted["difference"], -0.02, places=6)
        self.assertEqual(result["numbers"]["simpson_found_in"], ["platform"])
        for segment in platform["segments"].values():
            self.assertAlmostEqual(segment["difference"], -0.02, places=6)
        self.assertIn("simpson_detected", result["flags"])

    def test_flags_a_headline_that_is_mostly_user_mix(self):
        # Treatment really is 6 points better in each group (15 % and 35 %), but the headline
        # says 18 points: two thirds of it is mix, and "better" stays "better".
        with tempfile.TemporaryDirectory() as folder:
            result = segment_breakdown("exp_0001", db_path=paradox_db(folder, android=30, ios=280))
        numbers = result["numbers"]
        self.assertEqual(numbers["overall"]["conclusion"], "treatment_higher")
        platform = numbers["groupings"]["platform"]
        self.assertEqual(platform["adjusted_for_mix"]["conclusion"], "treatment_higher")
        self.assertAlmostEqual(platform["share_of_headline_removed_by_mix"], 2 / 3, places=3)
        self.assertIn("simpson_detected", result["flags"])

    def test_paradox_behind_duplicates_needs_both_corrections_to_estimate(self):
        # Same data, but every treatment record is saved twice.
        with tempfile.TemporaryDirectory() as folder:
            db = paradox_db(folder)
            con = duckdb.connect(str(db))
            con.execute("INSERT INTO events SELECT * FROM events WHERE user_id LIKE 'treatment%'")
            con.close()
            raw = segment_breakdown("exp_0001", db_path=db)["flags"]
            cleaned = segment_breakdown("exp_0001", db_path=db, data="cleaned")["flags"]
            one = [effect_estimate("exp_0001", db_path=db, **fix)["numbers"]["difference"]
                   for fix in ({"data": "cleaned"}, {"adjust": "user_mix"})]
            both = effect_estimate("exp_0001", db_path=db, data="cleaned", adjust="user_mix")
        self.assertIn("simpson_detected", raw)  # the mix is 55 % of the raw headline
        self.assertIn("simpson_detected", cleaned)
        self.assertTrue(all(difference > 0 for difference in one), one)
        self.assertAlmostEqual(both["numbers"]["difference"], -0.02, places=6)


class NoveltyTest(unittest.TestCase):
    def test_matches_hand_computed_fading_lead(self):
        # 100 users per arm. Treatment clickers on days 1-7: 60, 50, ... 0; control: 20 daily.
        # The daily lead is +.4, +.3, ... -.2, so it shrinks by exactly 0.1 per day.
        daily = {"treatment": [60, 50, 40, 30, 20, 10, 0] + [20] * 7, "control": [20] * 14}
        with tempfile.TemporaryDirectory() as folder:
            db = tiny_db(folder, {"exp_0001": (0.5, 100, 100)})
            con = duckdb.connect(str(db))
            con.execute("UPDATE experiments SET primary_metric = 'clicks_per_user', end_date = '2026-01-14'")
            con.execute("UPDATE assignments SET assigned_at = '2026-01-01'")
            for arm, clickers in daily.items():
                for day, count in enumerate(clickers):
                    con.execute("""INSERT INTO events SELECT 'exp_0001', ? || i, ? || i || '-' || ?,
                                   TIMESTAMP '2026-01-01 01:00' + to_days(?), 'click', 1
                                   FROM range(?) t(i)""", [arm, arm, day, day, count])
            con.close()
            result = novelty_check("exp_0001", db_path=db)
            later = effect_estimate("exp_0001", db_path=db, days="later")["numbers"]
            # Save every first-day treatment record twice: raw sees a steeper fade, cleaned does not.
            # (Day 7 has no treatment events at all, so cleaning also leaves that hour out.)
            before = novelty_check("exp_0001", db_path=db, data="cleaned")["numbers"]
            con = duckdb.connect(str(db))
            con.execute("INSERT INTO events SELECT * FROM events WHERE event_id LIKE 'treatment%-0'")
            con.close()
            doubled = novelty_check("exp_0001", db_path=db)["numbers"]
            cleaned = novelty_check("exp_0001", db_path=db, data="cleaned")["numbers"]
            con = duckdb.connect(str(db))
            con.execute("""INSERT INTO events SELECT exp_id, user_id, NULL, ts, event_type, value
                           FROM events WHERE event_id = 'control0-1'""")
            con.close()
            no_id = novelty_check("exp_0001", db_path=db, data="cleaned")["numbers"]
        self.assertLess(doubled["trend_slope_per_day"], -0.1)
        self.assertAlmostEqual(cleaned["trend_slope_per_day"], before["trend_slope_per_day"], places=6)
        self.assertEqual(cleaned["events_removed"] - before["events_removed"], 60)
        # A record without an id is counted both ways, so it never changes the number removed.
        self.assertEqual(no_id["events_removed"], cleaned["events_removed"])
        numbers = result["numbers"]
        self.assertAlmostEqual(numbers["trend_slope_per_day"], -0.1, places=6)
        self.assertAlmostEqual(numbers["early_days"]["difference"], 0.3, places=6)
        self.assertAlmostEqual(numbers["late_days"]["difference"], -0.1, places=6)
        self.assertIn("novelty_detected", result["flags"])
        self.assertAlmostEqual(later["difference"], 0.0, places=6)


def check_claim_testing(test):
    """A note claim is tested only where it points, and never raises a flag."""
    # 100 users per group log 20 clicks an hour for hours 0-9 on two days. The new design is
    # silent for hours 5 and 6 on 2 January, and 30 of its 3 January records are saved twice.
    with tempfile.TemporaryDirectory() as folder:
        db = tiny_db(folder, {"exp_0001": (0.5, 100, 100)})
        con = duckdb.connect(str(db))
        con.execute("""UPDATE experiments SET primary_metric = 'clicks_per_user',
                       start_date = '2026-01-01', end_date = '2026-01-14'""")
        con.execute("UPDATE assignments SET assigned_at = '2026-01-01'")
        for day, silent in ((2, (5, 6)), (3, ())):
            for arm in ("control", "treatment"):
                for hour in set(range(10)) - set(silent if arm == "treatment" else ()):
                    con.execute("""INSERT INTO events SELECT 'exp_0001', ? || i,
                                   ? || i || '-' || ? || '-' || ?,
                                   make_timestamp(2026, 1, ?, ?, 0, 0), 'click', 1
                                   FROM range(20) t(i)""", [arm, arm, day, hour, day, hour])
        con.execute("""INSERT INTO events SELECT * FROM events WHERE user_id LIKE 'treatment%'
                       AND CAST(ts AS DATE) = '2026-01-03' ORDER BY event_id LIMIT 30""")
        con.close()

        def found(**claim):
            result = note_check("exp_0001", db_path=db, **claim)
            test.assertEqual(result["flags"], [])  # it can never make a cause
            return result["numbers"]["found"] if result["status"] == "ok" else result["status"]

        test.assertEqual(found(arm="treatment", from_date="2026-01-02"),
                         ["2 silent hours in the treatment group"])
        test.assertEqual(found(arm="control", from_date="2026-01-02"), [])
        test.assertEqual(found(arm="treatment", from_date="2026-01-03"),
                         ["clearly more repeated records in the treatment group"])
        # No date: the whole experiment, which here is also silent in both groups after day 3.
        whole = found(arm="not_stated")
        test.assertEqual((len(whole), "silent in both" in whole[2]), (3, True))
        test.assertEqual(len(found(arm="treatment", from_date="2026-01-02", to_date="2026-01-03")), 2)
        # In the agent, code takes the group and dates from the checked record, and a claim
        # test is not one of the limited checks.
        record = {"kind": "logging_change", "arm": "treatment", "from_date": "2026-01-02",
                  "to_date": "", "metric": ""}
        state = {"experiment_id": "exp_0001", "facts": {"note_claims": [record]}, "evidence": [],
                 "next_action": {"tool": "note_check", "options": {"claim": "1"}, "why": "w"},
                 "budget": {"checks": config.MAX_CHECKS}}
        with mock.patch.object(config, "DB_PATH", db):
            ran = test_node(state)
        numbers = ran["evidence"][0]["result"]["numbers"]
        test.assertEqual((numbers["arm"], numbers["from_date"], numbers["to_date"]),
                         ("treatment", "2026-01-02", "2026-01-02"))
        test.assertEqual(ran["budget"]["checks"], config.MAX_CHECKS)
        # The first day is never judged silent, and nothing was logged then.
        test.assertEqual(found(arm="both", from_date="2026-01-01"), "insufficient_data")
    claim = {"kind": "logging_change", "arm": "treatment", "from_date": "2026-01-02",
             "to_date": "", "metric": ""}
    other = {**claim, "kind": "traffic_change"}
    item = {"tool": "note_check", "options": {"claim": "1"}, "why": "",
            "result": {"status": "ok", "flags": [], "numbers": {"trouble_found": False}}}
    test.assertEqual(quarantine.untested([claim, other, claim], [item]), ["3"])
    test.assertIn("(not testable)", quarantine.claim_line(other, [item], 2))
    test.assertIn("(not tested)", quarantine.claim_line(claim, [item], 3))
    test.assertIn("no logging trouble there [0]", quarantine.claim_line(claim, [item], 1))


class LoggingTest(unittest.TestCase):
    def test_finds_duplicates_and_silent_hours_and_cleans_them(self):
        # Each arm really logs 20 clicks an hour for 10 hours. Treatment then goes silent for
        # 2 of those hours, and 30 of its records are saved twice.
        with tempfile.TemporaryDirectory() as folder:
            db = tiny_db(folder, {"exp_0001": (0.5, 100, 100)})
            con = duckdb.connect(str(db))
            con.execute("""UPDATE experiments SET primary_metric = 'clicks_per_user',
                           start_date = '2026-01-01', end_date = '2026-01-14'""")
            con.execute("UPDATE assignments SET assigned_at = '2026-01-01'")
            con.execute("""INSERT INTO events VALUES
                           ('exp_0001', 'control0', 'odd', '2026-01-02', 'clk', 1)""")
            for arm, silent in (("control", ()), ("treatment", (5, 6))):
                for hour in set(range(10)) - set(silent):
                    con.execute("""INSERT INTO events SELECT 'exp_0001', ? || i, ? || i || '-' || ?,
                                   TIMESTAMP '2026-01-02' + to_hours(?), 'click', 1
                                   FROM range(20) t(i)""", [arm, arm, hour, hour])
            con.execute("""INSERT INTO events SELECT * FROM events WHERE user_id LIKE 'treatment%'
                           ORDER BY event_id LIMIT 30""")
            con.close()
            result = logging_check("exp_0001", db_path=db)
            naive = effect_estimate("exp_0001", db_path=db)["numbers"]
            clean = effect_estimate("exp_0001", db_path=db, data="cleaned")["numbers"]
        arms = result["numbers"]["arms"]
        self.assertEqual((arms["treatment"]["duplicate_rows"], arms["control"]["duplicate_rows"]), (30, 0))
        self.assertEqual((arms["treatment"]["missing_hours"], arms["control"]["missing_hours"]), (2, 0))
        self.assertIn("logging_anomaly", result["flags"])
        self.assertIn("unknown_event_types", result["flags"])
        self.assertIn("silent_hours", result["flags"])  # nobody logs anything after hour 10
        self.assertAlmostEqual(naive["difference"], -0.1, places=6)  # 190 vs 200 rows
        self.assertAlmostEqual(clean["difference"], 0.0, places=6)
        self.assertEqual((clean["events_removed"], clean["hours_excluded"]), (70, 2))
        check_claim_testing(self)


class ReviewerViewTest(unittest.TestCase):
    def test_reviewer_numbers_come_from_the_tool_results(self):
        with tempfile.TemporaryDirectory() as folder:
            db = paradox_db(folder)
            evidence = [{"tool": name, "options": {}, "why": "w", "result": tool("exp_0001", db_path=db)}
                        for name, tool in (("effect_estimate", effect_estimate),
                                           ("segment_breakdown", segment_breakdown))]
        # By hand: headline 23 % vs 13 % is +76.9 %; like with like 16.2 % vs 19 % is -10.5 %.
        self.assertIn("+76.9%", explain.headline(evidence))
        verdict = {"labels": ["simpson"], "trust": "not_trustworthy", "corrected_estimate": None}
        why = explain.reasons(verdict, evidence)[0]
        self.assertTrue("+76.9%" in why and "-10.5%" in why and why.endswith("[1]"), why)
        view = explain.check_view(1, evidence[1])
        self.assertEqual((view["answer"], view["state"]), ("Problem found", "problem"))

        # The number check: model text may use only numbers, number words and citations from code.
        facts = "Headline: +76.9% [0]\n[1] 1,066 users, -10.5%, saved twice, days 5-7"
        for fine in ("The +76.9% lead [0] becomes -10.5% [1].", "A 10.5 percent drop, 1066 users.",
                     "Records were saved twice on days 5 to 7 [0, 1].", "One group differs.",
                     "The two groups differ."):
            self.assertEqual(claim_check.check(fine, facts)[1], [], fine)
        for wrong in ("About 80%.", "A +10.5% gain.", "It rose 1066%.", "See [4].",
                      "Sales doubled.", "All three groups differ.", "76.9 users became 77."):
            self.assertTrue(claim_check.check(wrong, facts)[1], wrong)

        class Writer:
            text = ""

            def call(self, *args, **kwargs):
                return Reply("write_report", {"report": self.text}, 1, 1)

        state = {"experiment_id": "exp_0001", "status": "concluded", "evidence": evidence,
                 "verdict": rules.stopped("x", evidence), "budget": new_budget()}
        for text, kept in (("The lead is +76.9% [0].", True), ("The lead is +99% [0].", False),
                           ("Experiment 0001 looks fine.", False)):  # the id is not a fact
            writer = Writer()
            writer.text = text
            out = report.report_node(state, writer)
            self.assertEqual(text in out["report"], kept, text)
            self.assertEqual(out["events"][0]["type"], "number_check" if kept else "guardrail_block")
            self.assertIn("+76.9%", out["report"])  # the facts written by code always stay
        note = {**state["verdict"], "summary_by": "model", "summary": "It grew 500%."}
        self.assertNotIn("500%", report.plain_report({**state, "verdict": note}))


class ToolBoundaryTest(unittest.TestCase):
    def test_a_model_can_only_pass_declared_arguments(self):
        for name, args, error in (
                ("effect_estimate", {"exp_id": "exp_0001", "db_path": "/etc/x"}, "invalid_argument"),
                ("effect_estimate", {"exp_id": "exp_0001", "data": "publish"}, "invalid_argument"),
                ("novelty_check", {"exp_id": "exp_0001", "data": "publish"}, "invalid_argument"),
                ("srm_check", {}, "invalid_argument"),
                ("srm_check", "exp_0001", "invalid_argument"),
                ("publish_report", {"exp_id": "exp_0001"}, "unknown_tool")):
            self.assertEqual(run_tool(name, args)["error"]["type"], error, (name, args))
        for schema in tool_schemas():
            self.assertNotIn("db_path", schema["function"]["parameters"]["properties"])

    def test_malformed_ids_are_rejected_and_not_echoed(self):
        # "١" etc. are Arabic-Indic digits: an earlier pattern accepted them.
        for bad in ("exp_١٢٣٤", "exp_0001\n", "x'; DROP TABLE events;--", "", None, 7):
            result = describe_experiment(bad)
            self.assertEqual(result["error"]["type"], "invalid_id", repr(bad))
            self.assertIsNone(result["exp_id"])


if __name__ == "__main__":
    unittest.main()
