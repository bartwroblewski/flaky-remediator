#!/usr/bin/env python3
import importlib.util
import shlex
import sys
import tempfile
import unittest
from pathlib import Path

REPRO_PATH = Path(__file__).resolve().parents[1] / "scripts" / "reproduce_flaky_test.py"
sys.path.insert(0, str(REPRO_PATH.parent))
spec = importlib.util.spec_from_file_location("reproduce_flaky_test", REPRO_PATH)
reproduce_flaky_test = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(reproduce_flaky_test)


class ReproduceFlakyTestTests(unittest.TestCase):
    def test_build_local_command_replaces_junitxml_output(self) -> None:
        job_info = {
            "pytest": {
                "command": "pytest --junitxml=report.xml tests/test_api.py",
            }
        }
        command = reproduce_flaky_test.build_local_command(
            job_info, Path("/tmp/local-report.xml")
        )
        self.assertEqual(
            command,
            [
                "pytest",
                "--junitxml=/tmp/local-report.xml",
                "tests/test_api.py",
            ],
        )

    def test_build_local_command_leaves_command_without_junitxml_unchanged(self) -> None:
        job_info = {"pytest": {"command": "pytest -q tests/test_api.py"}}
        command = reproduce_flaky_test.build_local_command(
            job_info, Path("/tmp/local-report.xml")
        )
        self.assertEqual(command, ["pytest", "-q", "tests/test_api.py"])

    def test_reproduce_job_detects_nonzero_exit_and_failed_test(self) -> None:
        code = "print('FAILED tests/test_api.py::test_timezone'); raise SystemExit(1)"
        job_info = {
            "pytest": {"command": shlex.join([sys.executable, "-c", code])},
        }
        with tempfile.TemporaryDirectory() as tmp:
            result = reproduce_flaky_test.reproduce_job(
                job_info, workdir=Path(tmp), timeout_seconds=10
            )

        self.assertTrue(result["reproduced"])
        self.assertEqual(result["exit_code"], 1)
        self.assertEqual(result["failed_tests"], ["tests/test_api.py::test_timezone"])

    def test_reproduce_job_detects_successful_run(self) -> None:
        code = "print('1 passed')"
        job_info = {
            "pytest": {"command": shlex.join([sys.executable, "-c", code])},
        }
        with tempfile.TemporaryDirectory() as tmp:
            result = reproduce_flaky_test.reproduce_job(
                job_info, workdir=Path(tmp), timeout_seconds=10
            )

        self.assertFalse(result["reproduced"])
        self.assertEqual(result["exit_code"], 0)
        self.assertNotIn("failed_tests", result)


if __name__ == "__main__":
    unittest.main()
