#!/usr/bin/env python3
import importlib.util
import tempfile
import unittest
from pathlib import Path

SEARCH_PATH = Path(__file__).resolve().parents[1] / "scripts" / "flaky_code_search.py"
spec = importlib.util.spec_from_file_location("flaky_code_search", SEARCH_PATH)
flaky_code_search = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(flaky_code_search)


class FlakyCodeSearchTests(unittest.TestCase):
    def test_regex_search_with_globs_and_context(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src").mkdir()
            (root / "src" / "a.py").write_text(
                "def set_default_rate():\n    return 1\n", encoding="utf-8"
            )
            (root / "src" / "b.txt").write_text("set_default_rate\n", encoding="utf-8")
            (root / "ignored").mkdir()
            (root / "ignored" / "c.py").write_text("set_default_rate\n", encoding="utf-8")

            result = flaky_code_search.search_repo(
                root,
                r"set_default_\w+",
                globs=["*.py"],
                context_lines=1,
            )

            self.assertEqual(result["match_count"], 2)
            files = [match["file"] for match in result["matches"]]
            self.assertIn("src/a.py", files)
            self.assertIn("ignored/c.py", files)
            self.assertNotIn("src/b.txt", files)
            first = next(m for m in result["matches"] if m["file"] == "src/a.py")
            self.assertEqual(first["line"], 1)
            self.assertEqual(first["after"], ["return 1"])

    def test_path_filter_fixed_string_case_insensitive_and_limit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tests").mkdir()
            (root / "tests" / "test_a.py").write_text(
                "SET_DEFAULT_X = 1\nSET_DEFAULT_X = 2\n", encoding="utf-8"
            )
            (root / "other.py").write_text("set_default_x = 3\n", encoding="utf-8")

            result = flaky_code_search.search_repo(
                root,
                "set_default_x",
                paths=["tests"],
                fixed_strings=True,
                case_sensitive=False,
                max_matches=1,
            )

            self.assertEqual(result["match_count"], 1)
            self.assertTrue(result.get("truncated"))
            self.assertEqual(result["matches"][0]["file"], "tests/test_a.py")


if __name__ == "__main__":
    unittest.main()
