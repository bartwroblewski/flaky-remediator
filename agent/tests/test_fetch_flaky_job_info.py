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
2025-01-01T00:00:00.0000000Z ##[group]Run pytest tests/test_api.py
2025-01-01T00:00:00.0000000Z pytest tests/test_api.py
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
    def test_parse_pytest_log_extracts_command_and_failures(self) -> None:
        parsed = flaky_job.parse_pytest_log(SAMPLE_LOG)

        self.assertEqual(parsed["command"], "pytest tests/test_api.py")
        self.assertIn("tests/test_api.py::test_timezone", parsed["failed_tests"])
        self.assertEqual(
            parsed["failure_messages"]["tests/test_api.py::test_timezone"],
            "AssertionError",
        )

    def test_parse_junit_documents_extracts_failures_and_errors(self) -> None:
        parsed = flaky_job.parse_junit_documents([("report.xml", SAMPLE_JUNIT)])

        self.assertEqual(parsed["tests_total"], 3)
        self.assertEqual(len(parsed["failures"]), 2)

        by_test = {failure["test"]: failure for failure in parsed["failures"]}
        self.assertEqual(by_test["tests.test_api.test_timezone"]["type"], "AssertionError")
        self.assertEqual(by_test["tests.test_api.test_date"]["file"], "tests/test_api.py")
        self.assertEqual(by_test["tests.test_api.test_date"]["type"], "RuntimeError")
        self.assertEqual(by_test["tests.test_api.test_timezone"]["traceback"], "full traceback")
        self.assertEqual(by_test["tests.test_api.test_date"]["traceback"], "error traceback")


    def test_long_pytest_command_and_traceback_are_not_truncated(self) -> None:
        long_command = (
            "pytest "
            + " ".join(
                f"tests/test_suite_{index:03d}.py::test_case_{index:04d}"
                for index in range(1, 30)
            )
            + " --junitxml=report.xml"
        )
        log = f"2025-01-01T00:00:00.0000000Z {long_command}\n"
        parsed = flaky_job.parse_pytest_log(log)
        self.assertEqual(parsed["command"], long_command)
        self.assertNotIn("... [truncated]", parsed["command"])

        full_traceback = "\n".join([f"frame {i}" for i in range(200)])
        junit = f"""<testsuite><testcase classname="tests.test_api" name="test_x"><failure message="AssertionError: boom" type="AssertionError">{full_traceback}</failure></testcase></testsuite>""".encode()
        failures = flaky_job.parse_junit_documents([("report.xml", junit)])["failures"]
        self.assertEqual(failures[0]["message"], "AssertionError: boom")
        self.assertEqual(failures[0]["traceback"], full_traceback)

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
