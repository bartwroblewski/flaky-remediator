#!/usr/bin/env python3
import importlib.util
import subprocess
import tempfile
import unittest
from pathlib import Path

PREPARE_PATH = Path(__file__).resolve().parents[1] / "scripts" / "prepare_target_repo.py"
spec = importlib.util.spec_from_file_location("prepare_target_repo", PREPARE_PATH)
prepare_target_repo_module = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(prepare_target_repo_module)


def git(args: list[str], cwd: Path) -> str:
    return subprocess.check_output(["git", *args], cwd=str(cwd), text=True).strip()


class PrepareTargetRepoTests(unittest.TestCase):
    def test_checks_out_requested_sha_in_existing_local_repo(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            workdir = Path(tmp) / "workdir"
            workdir.mkdir()

            git(["init", "-q"], workdir)
            git(["config", "user.name", "Test"], workdir)
            git(["config", "user.email", "test@example.com"], workdir)
            (workdir / "app.py").write_text("first\n", encoding="utf-8")
            git(["add", "."], workdir)
            git(["commit", "-qm", "first"], workdir)
            first_sha = git(["rev-parse", "HEAD"], workdir)

            (workdir / "app.py").write_text("second\n", encoding="utf-8")
            git(["add", "."], workdir)
            git(["commit", "-qm", "second"], workdir)

            # Simulate dirty/stale files in the target image checkout.
            (workdir / "app.py").write_text("stale\n", encoding="utf-8")

            result = prepare_target_repo_module.prepare_target_repo(
                {"sha": first_sha},
                workdir=workdir,
            )

            self.assertTrue(result["checked_out"])
            self.assertEqual(result["sha"], first_sha)
            self.assertEqual(git(["rev-parse", "HEAD"], workdir), first_sha)
            self.assertEqual((workdir / "app.py").read_text(encoding="utf-8"), "first\n")


if __name__ == "__main__":
    unittest.main()
