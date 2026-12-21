
import json
from pathlib import Path
import unittest

from stockbench.engines.intervals import rules

ROOT = Path(__file__).resolve().parents[1]


class CatalogueTests(unittest.TestCase):
    def test_complete_formula_set_matches_frozen_witnesses(self):
        import stockbench

        packaged = Path(stockbench.__file__).parent / "rules"
        actual = {clause for file in packaged.rglob("*.datalogmtl") for _, _, clause in rules(file)}
        expected = json.loads(
            (ROOT / "verification/cases/rule_index.json").read_text(encoding="utf-8")
        )
        self.assertEqual(len(actual), 52)
        self.assertEqual(actual, {entry["source"] for entry in expected.values()})
        self.assertEqual(
            set(expected), {p.name for p in (ROOT / "verification/cases/clauses").iterdir()}
        )
        for rule_id, info in expected.items():
            witness = ROOT / "verification/cases/clauses" / rule_id / "program.rules"
            bodies = [clause.split(":-")[1] for _, _, clause in rules(witness)]
            self.assertEqual(bodies, [info["source"].split(":-")[1]])


if __name__ == "__main__":
    unittest.main()
