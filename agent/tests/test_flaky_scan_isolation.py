#!/usr/bin/env python3
import importlib.util
import tempfile
import unittest
from pathlib import Path

SCAN_PATH = Path(__file__).resolve().parents[1] / "scripts" / "flaky_scan_isolation.py"
spec = importlib.util.spec_from_file_location("flaky_scan_isolation", SCAN_PATH)
flaky_scan_isolation = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(flaky_scan_isolation)


class FlakyScanIsolationTests(unittest.TestCase):
    def test_scan_finds_shared_class_state_mutator_and_order_dependent_tests(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "business_logic.py").write_text(
                """
class BankAccount:
    _audit_log = []

    def deposit(self, amount):
        BankAccount._audit_log.append(amount)

    @classmethod
    def get_audit_summary(cls):
        return ",".join(cls._audit_log)

    @classmethod
    def reset_audit(cls):
        cls._audit_log = []
""",
                encoding="utf-8",
            )
            tests_dir = root / "tests"
            tests_dir.mkdir()
            (tests_dir / "test_bank.py").write_text(
                """
from business_logic import BankAccount

def test_deposit():
    account = BankAccount()
    account.deposit(10)

def test_audit_summary():
    assert BankAccount.get_audit_summary() == ""
""",
                encoding="utf-8",
            )

            result = flaky_scan_isolation.scan_isolation(root)
            kinds = {finding["kind"] for finding in result["findings"]}
            self.assertIn("shared_class_state", kinds)
            self.assertIn("class_state_mutator", kinds)
            self.assertIn("order_dependent_test", kinds)
            self.assertEqual(result["files_scanned"], 2)
            groups = result.get("groups") or []
            self.assertEqual(len(groups), 1)
            self.assertEqual(groups[0]["shared_state"], "BankAccount._audit_log")
            self.assertEqual(groups[0]["suggested_reset"]["symbol"], "BankAccount.reset_audit")
            self.assertTrue(groups[0]["mutators"])
            self.assertTrue(groups[0]["tests"])

    def test_scan_finds_mutated_module_global_and_unreset_fixture(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "test_state.py").write_text(
                """
import pytest

state = []

@pytest.fixture
def seed_state():
    state.append("dirty")

def test_one():
    assert state == []
""",
                encoding="utf-8",
            )

            result = flaky_scan_isolation.scan_isolation(root)
            kinds = {finding["kind"] for finding in result["findings"]}
            self.assertIn("module_global", kinds)
            self.assertIn("unreset_fixture", kinds)


if __name__ == "__main__":
    unittest.main()
