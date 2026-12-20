from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from codex_mission_control.goals import (
    GoalError,
    GoalSpec,
    create_goal_packet,
    render_native_goal,
)


class GoalTests(unittest.TestCase):
    def test_create_goal_packet_and_render_command(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            spec = GoalSpec(
                slug="order-health",
                title="Order feed health",
                outcome="Detect stale and missing order snapshots.",
                verification="Run the synthetic feed-health demo and canonical check.",
                constraints=("No production writes.", "Standard library only."),
                boundaries=("Work only in src/feed_health and tests.",),
            )
            created = create_goal_packet(Path(temporary_directory), spec)

            self.assertEqual(
                sorted(path.name for path in created.iterdir()),
                [
                    "ASSIGNMENTS.md",
                    "DECISIONS.md",
                    "EVIDENCE.md",
                    "FINAL-GATE.md",
                    "GOAL.md",
                    "WORKGRAPH.md",
                ],
            )
            command = render_native_goal(created / "GOAL.md")
            self.assertTrue(command.startswith("/goal "))
            self.assertIn("Detect stale and missing order snapshots.", command)
            self.assertIn("No production writes.", command)
            self.assertIn("If blocked:", command)

    def test_refuses_overwrite(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            spec = GoalSpec("safe-goal", "Safe", "Do it.", "Verify it.")
            root = Path(temporary_directory)
            create_goal_packet(root, spec)
            with self.assertRaises(GoalError):
                create_goal_packet(root, spec)

    def test_rejects_unsafe_slug(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            spec = GoalSpec("../escape", "Unsafe", "Do it.", "Verify it.")
            with self.assertRaises(GoalError):
                create_goal_packet(Path(temporary_directory), spec)


if __name__ == "__main__":
    unittest.main()
