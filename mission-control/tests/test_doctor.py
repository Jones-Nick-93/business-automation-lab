from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from codex_mission_control.doctor import inspect_project  # noqa: E402
from codex_mission_control.registry import Project  # noqa: E402


def make_project(path: Path) -> Project:
    return Project(
        id="fixture",
        name="Fixture",
        canonical_path=str(path),
        repository_class="private",
        runtime="local-rnd",
        check_command="python scripts/check.py",
        deployment_target="none",
    )


class DoctorTests(unittest.TestCase):
    def test_reports_missing_canonical_directory(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            missing = Path(temporary_directory) / "missing"
            report = inspect_project(make_project(missing), missing)

            self.assertFalse(report.canonical_path_exists)
            self.assertFalse(report.git.is_worktree)
            self.assertIn("canonical project directory does not exist", report.warnings)

    def test_reads_only_receipt_status_and_timestamp(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            runtime = root / ".codex" / "runtime"
            runtime.mkdir(parents=True)
            (runtime / "task-state.md").write_text("# Task State\n", encoding="utf-8")
            (runtime / "check-receipt.json").write_text(
                json.dumps(
                    {
                        "schemaVersion": "1.0",
                        "status": "pass",
                        "generatedBy": "codex",
                        "completedAt": "2026-09-30T12:00:00+00:00",
                        "steps": [],
                        "notes": ["private details are intentionally ignored"],
                    }
                ),
                encoding="utf-8",
            )

            report = inspect_project(make_project(root), root)

            self.assertTrue(report.runtime_evidence.task_state_present)
            self.assertTrue(report.runtime_evidence.check_receipt_present)
            self.assertEqual(report.runtime_evidence.check_status, "pass")
            self.assertEqual(
                report.runtime_evidence.check_completed_at,
                "2026-09-30T12:00:00+00:00",
            )

    @unittest.skipUnless(shutil.which("git"), "Git is not installed")
    def test_reports_git_branch_and_dirty_count(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            subprocess.run(
                ["git", "init", "-b", "main", str(root)],
                capture_output=True,
                text=True,
                check=True,
            )
            (root / "untracked.txt").write_text("fixture", encoding="utf-8")

            report = inspect_project(make_project(root), root)

            self.assertTrue(report.git.is_worktree)
            self.assertEqual(report.git.branch, "main")
            self.assertTrue(report.git.dirty)
            self.assertEqual(report.git.changed_entry_count, 1)


if __name__ == "__main__":
    unittest.main()
