#!/usr/bin/env python3
import importlib.util
import sys
import unittest
from pathlib import Path

BISECT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "bisect_flaky_test.py"
sys.path.insert(0, str(BISECT_PATH.parent))
spec = importlib.util.spec_from_file_location("bisect_flaky_test", BISECT_PATH)
bisect_flaky_test = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(bisect_flaky_test)


class BisectFlakyTestTests(unittest.TestCase):

    def test_resolve_batch_requires_target_in_batch(self) -> None:
        batch = ["a", "b", "target"]
        job_info = {"pytest": {"failed_tests": ["target"]}}
        target, resolved = bisect_flaky_test.resolve_batch(batch, None, job_info)
        self.assertEqual(target, "target")
        self.assertEqual(resolved, batch)

        with self.assertRaises(ValueError):
            bisect_flaky_test.resolve_batch(["a", "b"], None, job_info)

    def test_minimize_failing_sequence_finds_minimal_ordered_pair(self) -> None:
        def fails(sequence: list[str]) -> bool:
            if "target" not in sequence:
                return False
            target_idx = sequence.index("target")
            return "polluter_a" in sequence[:target_idx] and "polluter_b" in sequence[:target_idx]

        initial = ["noise_1", "polluter_a", "noise_2", "polluter_b", "target", "noise_3"]
        minimized = bisect_flaky_test.minimize_failing_sequence(
            "target", initial, fails
        )
        self.assertEqual(minimized, ["polluter_a", "polluter_b", "target"])

    def test_minimize_failing_sequence_reduces_to_single_polluter(self) -> None:
        def fails(sequence: list[str]) -> bool:
            if "target" not in sequence:
                return False
            target_idx = sequence.index("target")
            return "polluter" in sequence[:target_idx]

        initial = ["noise_1", "polluter", "noise_2", "target", "noise_3"]
        minimized = bisect_flaky_test.minimize_failing_sequence(
            "target", initial, fails
        )
        self.assertEqual(minimized, ["polluter", "target"])

    def test_minimize_failing_sequence_keeps_target_alone_when_it_fails_alone(self) -> None:
        initial = ["a", "target", "b"]
        minimized = bisect_flaky_test.minimize_failing_sequence(
            "target", initial, lambda sequence: "target" in sequence
        )
        self.assertEqual(minimized, ["target"])


if __name__ == "__main__":
    unittest.main()
