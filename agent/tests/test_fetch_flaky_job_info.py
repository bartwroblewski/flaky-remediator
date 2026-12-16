#!/usr/bin/env python3
import importlib.util
import unittest
from pathlib import Path

SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "fetch_flaky_job_info.py"
spec = importlib.util.spec_from_file_location("fetch_flaky_job_info", SCRIPT_PATH)
flaky_job = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(flaky_job)


SAMPLE_LOG = """
2025-01-01T00:00:00.0000000Z ##[group]Run pytest --randomly-seed=12345 tests/test_api.py
2025-01-01T00:00:00.0000000Z pytest --randomly-seed=12345 tests/test_api.py
2025-01-01T00:00:00.0000000Z ============================= test session starts ==============================
2025-01-01T00:00:00.0000000Z collected 2 items
2025-01-01T00:00:00.0000000Z tests/test_api.py ..F
2025-01-01T00:00:00.0000000Z =================================== FAILURES ===================================
2025-01-01T00:00:00.0000000Z ______________________________ test_timezone _____________________________________
2025-01-01T00:00:00.0000000Z def test_timezone():
2025-01-01T00:00:00.0000000Z >       assert result == "UTC"
2025-01-01T00:00:00.0000000Z E       AssertionError: assert "EST" == "UTC"
2025-01-01T00:00:00.0000000Z =========================== short test summary info ============================
2025-01-01T00:00:00.0000000Z FAILED tests/test_api.py::test_timezone - AssertionError
2025-01-01T00:00:00.0000000Z ============================== 1 failed in 0.12s ==============================
"""


SAMPLE_JUNIT = b"""<?xml version="1.0" encoding="utf-8"?>
<testsuites>
  <testsuite name="pytest" tests="3" failures="1" errors="1">
    <testcase classname="tests.test_api" name="test_timezone" file="tests/test_api.py" line="10">
      <failure message="AssertionError: assert 'EST' == 'UTC'" type="AssertionError">full traceback</failure>
    </testcase>
    <testcase classname="tests.test_api" name="test_date" file="tests/test_api.py" line="20">
      <error message="RuntimeError: setup failed" type="RuntimeError">error traceback</error>
    </testcase>
    <testcase classname="tests.test_api" name="test_ok" file="tests/test_api.py" line="30" />
  </testsuite>
</testsuites>
"""


class FlakyJobParserTests(unittest.TestCase):
    def test_parse_pytest_log_extracts_command_seed_and_failures(self) -> None:
        parsed = flaky_job.parse_pytest_log(SAMPLE_LOG)

        self.assertEqual(parsed["command"], "pytest --randomly-seed=12345 tests/test_api.py")
        self.assertEqual(parsed["seed"], 12345)
        self.assertIn("tests/test_api.py::test_timezone", parsed["failed_tests"])

    def test_trim_failure_log_starts_at_failures_section(self) -> None:
        trimmed = flaky_job.trim_failure_log(SAMPLE_LOG)

        self.assertTrue(trimmed.startswith("=================================== FAILURES"))
        self.assertIn("test_timezone", trimmed)
        self.assertNotIn("##[group]Run pytest", trimmed)

    def test_parse_junit_documents_extracts_failures_and_errors(self) -> None:
        parsed = flaky_job.parse_junit_documents([("report.xml", SAMPLE_JUNIT)])

        self.assertEqual(parsed["tests_total"], 3)
        self.assertEqual(len(parsed["failures"]), 2)

        by_test = {failure["test"]: failure for failure in parsed["failures"]}
        self.assertEqual(by_test["tests.test_api.test_timezone"]["type"], "AssertionError")
        self.assertEqual(by_test["tests.test_api.test_date"]["file"], "tests/test_api.py")
        self.assertEqual(by_test["tests.test_api.test_date"]["type"], "RuntimeError")

    def test_parse_repo_from_remote_forms(self) -> None:
        self.assertEqual(
            flaky_job.parse_repo_from_remote("https://github.com/owner/repo.git"),
            "owner/repo",
        )
        self.assertEqual(
            flaky_job.parse_repo_from_remote("git@github.com:owner/repo.git"),
            "owner/repo",
        )
        self.assertEqual(
            flaky_job.parse_repo_from_remote("owner/repo"),
            "owner/repo",
        )


if __name__ == "__main__":
    unittest.main()
