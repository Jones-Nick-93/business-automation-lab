from __future__ import annotations

import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from codex_mission_control.cli import main


class GoalCliTests(unittest.TestCase):
    def test_new_goal_and_goal_command(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                exit_code = main(
                    [
                        "new-goal",
                        "--slug",
                        "pipeline-health",
                        "--title",
                        "Pipeline health",
                        "--outcome",
                        "Expose failed jobs.",
                        "--verification",
                        "All unit tests pass.",
                        "--output-root",
                        str(root),
                    ]
                )
            self.assertEqual(exit_code, 0)
            goal_file = root / "pipeline-health" / "GOAL.md"
            command_output = io.StringIO()
            with contextlib.redirect_stdout(command_output):
                command_exit = main(["goal-command", "--goal", str(goal_file)])
            self.assertEqual(command_exit, 0)
            self.assertIn("/goal Expose failed jobs.", command_output.getvalue())


if __name__ == "__main__":
    unittest.main()
