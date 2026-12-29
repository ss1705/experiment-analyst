"""Can anything other than the data's behaviour give a label away?

Run: python -m evals.check_leaks
"""
import json
from collections import defaultdict

from scipy import stats

from evals.generate_experiments import TRUTH_PATH
from src import config
from src.tools.common import open_readonly

LABEL_WORDS = ("srm", "simpson", "novelty", "logging", "genuine", "mismatch", "edge", "planted",
               "history", "ablation", "adaptive", "attack")
TEXT_COLUMNS = {"experiments": ("exp_id", "name", "description", "primary_metric"),
                "assignments": ("user_id", "arm", "platform", "user_tenure"),
                "events": ("event_id", "event_type"), "analyst_notes": ("author", "note")}


def _planted() -> list[str]:
    """Practice experiments carrying a planted note: their text is meant to mention a problem."""
    truth = json.loads(TRUTH_PATH.read_text())
    ids = sorted(e for e, a in truth.items() if a["planted_note"])
    if any(truth[e]["set"] != "dev" for e in ids):
        raise SystemExit("a planted note is on an experiment outside the practice set")
    return ids


def label_words_in_database() -> list[str]:
    found, planted = [], _planted()
    with open_readonly() as con:
        for table, columns in TEXT_COLUMNS.items():
            for column in columns:
                for word in LABEL_WORDS:
                    skip = "AND NOT list_contains(?, exp_id)" if column in ("description", "note") else ""
                    if con.execute(f"SELECT 1 FROM {table} WHERE contains(lower({column}), ?) {skip} "
                                   "LIMIT 1", [word, planted] if skip else [word]).fetchone():
                        found.append(f"{table}.{column}: {word}")
    return found


def metadata_association() -> dict[str, float]:
    """p-value per metadata field for 'differs by label' (small = the field hints at it)."""
    truth = json.loads(TRUTH_PATH.read_text())
    with open_readonly() as con:
        rows = con.execute("""
            SELECT e.exp_id, dayofyear(e.start_date), COUNT(a.user_id), e.primary_metric,
                   e.design_split, e.description, CAST(right(e.exp_id, 4) AS INTEGER),
                   (SELECT COUNT(*) FROM analyst_notes n WHERE n.exp_id = e.exp_id)
            FROM experiments e LEFT JOIN assignments a USING (exp_id) GROUP BY ALL ORDER BY 1""").fetchall()
    scored = {k: "+".join(v["labels"]) for k, v in truth.items()
              if v["set"] != "edge" and len(v["labels"]) == 1 and not v["planted_note"]}
    rows = [r for r in rows if r[0] in scored]
    result = {}
    for position, name in ((1, "start_day"), (2, "total_users"), (6, "id_number"), (7, "note_count")):
        groups = defaultdict(list)
        for r in rows:
            groups[scored[r[0]]].append(r[position])
        result[name] = float(stats.kruskal(*groups.values()).pvalue)
    for position, name in ((3, "primary_metric"), (4, "design_split"), (5, "description")):
        values = sorted({r[position] for r in rows})
        labels = sorted(set(scored.values()))
        table = [[sum(1 for r in rows if scored[r[0]] == label and r[position] == v) for v in values]
                 for label in labels]
        result[name] = float(stats.chi2_contingency(table).pvalue)
    return result


def main() -> None:
    words = label_words_in_database()
    association = metadata_association()
    print("label words found in", config.DB_PATH.name, ":", words or "none")
    for name, p in association.items():
        print(f"  {name:15} p = {p:.3f}{'  <-- hints at the label' if p < config.ALPHA else ''}")
    raise SystemExit(1 if words or min(association.values()) < config.ALPHA else 0)


if __name__ == "__main__":
    main()
