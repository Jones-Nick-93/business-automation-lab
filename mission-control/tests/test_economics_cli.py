from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from codex_mission_control.cli import main


ROOT = Path(__file__).resolve().parents[1]


class EconomicsCliTests(unittest.TestCase):
    def test_route_record_and_report(self) -> None:
        route_output = io.StringIO()
        with contextlib.redirect_stdout(route_output):
            route_exit = main(
                [
                    "route-task",
                    "--policy",
                    str(ROOT / "config" / "model-policy.toml"),
                    "--task-kind",
                    "small-edit",
                    "--complexity",
                    "low",
                    "--risk",
                    "low",
                    "--json",
                ]
            )
        self.assertEqual(route_exit, 0)
        self.assertEqual(json.loads(route_output.getvalue())["rule_id"], "small-bounded")

        with tempfile.TemporaryDirectory() as temporary_directory:
            ledger = Path(temporary_directory) / "usage.jsonl"
            record_output = io.StringIO()
            with contextlib.redirect_stdout(record_output):
                record_exit = main(
                    [
                        "record-usage",
                        "--ledger",
                        str(ledger),
                        "--task-id",
                        "task-1",
                        "--project-id",
                        "fixture",
                        "--task-kind",
                        "small-edit",
                        "--agent-role",
                        "root",
                        "--actor-type",
                        "root",
                        "--model",
                        "demo-efficient-model",
                        "--reasoning-effort",
                        "low",
                        "--output-tokens",
                        "10",
                        "--result",
                        "verified",
                    ]
                )
            self.assertEqual(record_exit, 0)
            report_output = io.StringIO()
            with contextlib.redirect_stdout(report_output):
                report_exit = main(
                    ["economics-report", "--ledger", str(ledger), "--json"]
                )
        self.assertEqual(report_exit, 0)
        report = json.loads(report_output.getvalue())
        self.assertEqual(report["record_count"], 1)
        self.assertEqual(report["token_incomplete_records"], 1)
        self.assertIsNone(report["tokens_per_verified_outcome"])


if __name__ == "__main__":
    unittest.main()
