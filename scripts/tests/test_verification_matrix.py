"""Проверки реестра 06 без сборки, сети и запуска приложений."""

import unittest
from unittest.mock import patch

from scripts.migration import check_verification_matrix as matrix


class VerificationMatrixTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plan = matrix.read(matrix.MATRIX)
        cls.budgets = matrix.read(matrix.BUDGETS)
        cls.report = matrix.validate(cls.plan, cls.budgets, verbose=True)
        cls.cases = {case["case_id"]: case for case in cls.report["cases"]}

    def test_expanded_plan_is_not_execution(self):
        self.assertEqual(self.report["inventory_status"], "PASS")
        self.assertEqual(self.report["execution_status"], "NOT_RUN")
        self.assertEqual(self.report["release"], "RELEASE_NO_GO")
        self.assertEqual(len(self.cases), self.report["plan_cases"])
        self.assertEqual(set(self.report["status_counts"]), {"BLOCKED", "NOT_RUN"})
        for case in self.cases.values():
            self.assertTrue(all(case.get(field) for field in matrix.FIELDS), case["case_id"])
            self.assertNotEqual(case["owner"], "W")

    def test_full_product(self):
        rows = matrix.rows_from(self.plan)
        writes = [key for key in rows if key.startswith("W-")]
        faults = [key for key in rows if key.startswith("F-")]
        self.assertEqual((len(writes), len(faults)), (59, 12))
        for key in writes:
            for fault in faults:
                case = self.cases[f"{key}/{fault}"]
                self.assertEqual(case["owner"], rows[key]["owner"])
                self.assertEqual(case["status"], rows[key]["status"])
                self.assertIn(rows[fault]["expected"], case["expected"])
                self.assertIn(rows[key]["evidence"], case["evidence"])

    def test_historical_and_current_scope(self):
        self.assertEqual(self.report["dsl"], 26)
        self.assertEqual(self.report["http_baseline"],
                         {"MATCH": 16, "DIFFERENT": 35, "EXPECTATION_MISMATCH": 2})
        self.assertEqual(self.report["known_query_cases"], 98)
        self.assertEqual(self.report["legacy_routes"], 24)
        self.assertEqual(self.report["http_templates"], 42)
        self.assertEqual(self.report["profile_classes"], 18)
        self.assertEqual(self.cases["BASE-insert-bulk"]["requirement_id"], "P02")
        self.assertEqual(self.cases["BASE-invalid-limit"]["requirement_id"], "P04")
        self.assertIn("HTTP-GET B/export/csv-R", self.cases)
        self.assertNotIn("HTTP-GET /m6/capabilities-V", self.cases)
        self.assertNotIn("HTTP-GET /health-P", self.cases)

    def test_ui_links(self):
        self.assertEqual(self.report["ui_cases"], 209)
        self.assertEqual(len(self.report["ui_fixtures"]), 24)
        for group, fixture in ((range(65, 69), "IMPORT"), (range(165, 168), "CAT"),
                               (range(189, 191), "RESEARCH")):
            for index in group:
                case = self.cases[f"M03-UI-C{index:03}"]
                self.assertEqual(case["fixture"], fixture)
                self.assertEqual(case["requirement_id"], f"M03-UI-R{index:03}")
                self.assertEqual(case["status"], "NOT_RUN")

    def test_missing_rows(self):
        for key in ("P07", "ADR-003", "Q1-WRITE", "Q2-IO", "Q3-RUN", "Q4-G2", "F-loss",
                    "W-CompareAndDeleteEvent", "DSL-contains", "HTTP-GET B/export/csv"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                matrix.validate("\n".join(line for line in self.plan.splitlines()
                                          if not line.startswith(f"| {key} |")), self.budgets)

    def test_substitutions_at_constant_count(self):
        for old, new in (("DSL-print", "DSL-other"), ("W-Events", "W-Heartbeat"),
                         ("F-before", "F-unknown"), ("| NOT_RUN |", "| PASS |"),
                         ("| BLOCKED |", "| NOT_RUN |"), ("| VPR |", "| PR |"),
                         ("| DATA |", "| |"), ("| Bucket и receipt |", "| TBD |")):
            with self.subTest(old=old), self.assertRaises(ValueError):
                matrix.validate(self.plan.replace(old, new, 1), self.budgets)

    def test_budget_not_approved(self):
        for phrase in ("Все числа ниже предложены для обсуждения", "| Q1-CPU |", "| SCOPE |"):
            with self.subTest(phrase=phrase), self.assertRaises(ValueError):
                matrix.validate(self.plan, self.budgets.replace(phrase, ""))

    def test_baseline_drift(self):
        original = matrix.read
        for name in ("UI.md", "cases.json", "DECISIONS.md", "known_failures.txt"):
            def changed(path):
                return original(path) + "\n| drift |" if path.name == name else original(path)

            with self.subTest(name=name), patch.object(matrix, "read", changed):
                with self.assertRaisesRegex(ValueError, "baseline"):
                    list(matrix.baseline_cases())


if __name__ == "__main__":
    unittest.main()
