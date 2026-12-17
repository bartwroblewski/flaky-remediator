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


    def test_with_seed_appends_or_replaces_seed_option(self) -> None:
        self.assertEqual(
            reproduce_flaky_test.with_seed(["pytest", "-q"], 123),
            ["pytest", "-q", "--randomly-seed=123"],
        )
        self.assertEqual(
            reproduce_flaky_test.with_seed(
                ["pytest", "--randomly-seed=1", "-q"], 123
            ),
            ["pytest", "--randomly-seed=123", "-q"],
        )

    def test_extract_seed_from_output(self) -> None:
        output = "Using --randomly-seed=1428126891\n1 failed"
        self.assertEqual(reproduce_flaky_test.extract_seed(output), 1428126891)

    def test_order_test_ids_modes(self) -> None:
        tests = ["a", "b", "c"]
        self.assertEqual(
            reproduce_flaky_test.order_test_ids(tests, "default", ["b"]),
            ["a", "b", "c"],
        )
        self.assertEqual(
            reproduce_flaky_test.order_test_ids(tests, "reverse", ["b"]),
            ["c", "b", "a"],
        )
        self.assertEqual(
            reproduce_flaky_test.order_test_ids(tests, "failed-first", ["b"]),
            ["b", "a", "c"],
        )
        self.assertEqual(
            reproduce_flaky_test.order_test_ids(tests, "failed-last", ["b"]),
            ["a", "c", "b"],
        )


    def test_parse_orders_accepts_unique_valid_modes(self) -> None:
        self.assertEqual(
            reproduce_flaky_test.parse_orders("reverse, failed-first,reverse"),
            ["reverse", "failed-first"],
        )
        with self.assertRaises(ValueError):
            reproduce_flaky_test.parse_orders("bogus")

    def test_make_matrix_row_is_concise(self) -> None:
        row = reproduce_flaky_test.make_matrix_row(
            {
                "reproduced": True,
                "exit_code": 1,
                "failed_tests": ["tests/test_bank.py::test_audit_summary"],
                "duration_ms": 99,
            },
            seed=123,
        )
        self.assertEqual(
            row,
            {
                "reproduced": True,
                "seed": 123,
                "failed_tests": ["tests/test_bank.py::test_audit_summary"],
            },
        )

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
