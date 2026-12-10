import importlib.util
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[2] / "migration" / "check_ui_case_inventory.py"
SPEC = importlib.util.spec_from_file_location("check_ui_case_inventory", SCRIPT)
inventory = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(inventory)


class UiCaseInventoryTest(unittest.TestCase):
    def setUp(self):
        self.baseline = inventory.INVENTORY.read_text(encoding="utf-8")
        self.first = next(line for line in self.baseline.splitlines()
                          if line.startswith("|") and "M03-UI-C001" in line)

    def report(self, content):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "UI.md"
            path.write_text(content, encoding="utf-8")
            return inventory.read_inventory(path)

    def test_current_inventory_contains_all_required_cases(self):
        result = inventory.read_inventory(inventory.INVENTORY)
        self.assertEqual(result["inventory_status"], "PASS", result["errors"])
        self.assertEqual(result["inventory_case_count"], 209)
        self.assertEqual(result["execution_status"], "NOT_RUN")
        self.assertEqual({row["status"] for row in result["cases"]}, {"NOT_RUN"})
        self.assertTrue(all(row["required"] for row in result["cases"]))

    def test_missing_case_is_rejected(self):
        result = self.report(self.baseline.replace(self.first, "", 1))
        self.assertEqual(result["inventory_status"], "FAIL")
        self.assertIn("missing cases: M03-UI-C001", result["errors"])

    def test_duplicate_case_is_rejected(self):
        result = self.report(self.baseline.replace(self.first, self.first + "\n" + self.first, 1))
        self.assertEqual(result["inventory_status"], "FAIL")
        self.assertIn("M03-UI-C001: duplicate case", result["errors"])

    def test_mismatched_requirement_is_rejected(self):
        row = self.first.replace("M03-UI-R001", "M03-UI-R002")
        result = self.report(self.baseline.replace(self.first, row, 1))
        self.assertEqual(result["inventory_status"], "FAIL")
        self.assertTrue(any("invalid requirement/case pair" in error for error in result["errors"]))

    def test_unknown_fixture_is_rejected(self):
        row = self.first.replace("| BOOT |", "| UNKNOWN |")
        result = self.report(self.baseline.replace(self.first, row, 1))
        self.assertEqual(result["inventory_status"], "FAIL")
        self.assertIn("M03-UI-C001: undeclared fixture UNKNOWN", result["errors"])


if __name__ == "__main__":
    unittest.main()
