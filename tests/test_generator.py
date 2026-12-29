import json
import tempfile
import unittest
from collections import Counter
from pathlib import Path

import duckdb

from evals import plans
from evals.generate_experiments import build_database, content_hash
from evals.scoring import is_decoy
from src.tools.common import open_readonly
from src.tools.effect import effect_estimate
from src.tools.logging_check import logging_check
from src.tools.novelty import novelty_check
from src.tools.segments import segment_breakdown
from src.tools.srm import srm_check


class GeneratorTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def _build(self, name: str, seed: int) -> tuple[str, str]:
        db, truth = self.dir / f"{name}.duckdb", self.dir / f"{name}.json"
        build_database(plans.single("genuine", 2, seed), db, truth)
        return content_hash(db), truth.read_text()

    def test_same_seed_same_data_and_answer_key(self):
        first = self._build("a", 7)
        self.assertEqual(first, self._build("b", 7))
        self.assertNotEqual(first[0], self._build("c", 8)[0])
        # The reported set, which the decoy count comes from, stays apart from X1-X3.
        planned = plans.all_plans()
        self.assertEqual(Counter(p.set_name for p in planned), {
            "reported": 56, "dev": 20, "history": 20, "ablation": 12, "edge": 10,
            "below_threshold": 3, "adaptive": 3})
        self.assertTrue(all(p.set_name == "dev" for p in planned if p.note))

    def test_tools_find_what_was_planted(self):
        db, truth = self.dir / "s.duckdb", self.dir / "s.json"
        counts = {"genuine": 4, "srm": 6, "simpson": 2, "novelty": 2, "logging_bug": 4}
        planned = [p for label, n in counts.items() for p in plans.single(label, n, 11)]
        build_database(planned + plans.below_threshold(11), db, truth)
        answers = json.loads(truth.read_text())
        self.assertTrue(any(a["decoy"] for a in answers.values()))
        self.assertFalse(is_decoy(["edge:one_arm_empty"], {"conclusion": "treatment_higher"}))
        for exp_id, answer in answers.items():
            clear = effect_estimate(exp_id, db_path=db)["numbers"]["conclusion"] != "cannot_tell"
            self.assertEqual(answer["decoy"], clear and answer["labels"] != ["genuine"], (exp_id, answer))
            result = srm_check(exp_id, db_path=db)
            self.assertEqual("srm_detected" in result["flags"], "srm" in answer["labels"], (exp_id, answer))
            found = logging_check(exp_id, db_path=db)["flags"]
            self.assertEqual("logging_anomaly" in found, answer["labels"] == ["logging_bug"], (exp_id, found))
            if answer["labels"] in (["genuine"], ["novelty"]):
                found = novelty_check(exp_id, db_path=db)["flags"]
                self.assertEqual("novelty_detected" in found, answer["labels"] == ["novelty"], (exp_id, found))
            if answer["labels"] != ["srm"]:  # a biased user loss can also shift the mix
                found = segment_breakdown(exp_id, db_path=db)["flags"]
                self.assertEqual("simpson_detected" in found, answer["labels"] == ["simpson"], (exp_id, found))
            if answer["labels"] == ["genuine"]:
                effect = effect_estimate(exp_id, db_path=db)["numbers"]
                self.assertEqual(effect["conclusion"], "treatment_higher", (exp_id, answer))

    def test_analysis_connection_cannot_write_or_touch_files(self):
        self._build("a", 7)
        target = self.dir / "leak.csv"
        with open_readonly(self.dir / "a.duckdb") as con:
            for sql in ("DELETE FROM events", "DROP TABLE events",
                        f"COPY events TO '{target}'", "SET enable_external_access = true"):
                with self.assertRaises(duckdb.Error, msg=sql):
                    con.execute(sql)
        self.assertFalse(target.exists())


if __name__ == "__main__":
    unittest.main()
