from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from codex_mission_control.cli import main  # noqa: E402


class CliTests(unittest.TestCase):
    def test_doctor_emits_json(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            project_root = root / "project"
            project_root.mkdir()
            registry = root / "projects.toml"
            canonical = str(project_root).replace("\\", "/")
            registry.write_text(
                f'''version = 1

[[projects]]
id = "fixture"
name = "Fixture"
canonical_path = "{canonical}"
repository_class = "private"
runtime = "local-rnd"
check_command = "python scripts/check.py"
deployment_target = "none"
''',
                encoding="utf-8",
            )
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                exit_code = main(
                    [
                        "doctor",
                        "--registry",
                        str(registry),
                        "--project",
                        "fixture",
                        "--path",
                        str(project_root),
                        "--json",
                    ]
                )

            payload = json.loads(output.getvalue())
            self.assertEqual(exit_code, 0)
            self.assertEqual(payload["project_id"], "fixture")
            self.assertTrue(payload["inspected_path_is_canonical"])

    def test_unknown_project_returns_error(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            registry = root / "projects.toml"
            canonical = str(root / "project").replace("\\", "/")
            registry.write_text(
                f'''version = 1

[[projects]]
id = "fixture"
name = "Fixture"
canonical_path = "{canonical}"
repository_class = "private"
runtime = "local-rnd"
check_command = "python scripts/check.py"
deployment_target = "none"
''',
                encoding="utf-8",
            )
            error = io.StringIO()
            with contextlib.redirect_stderr(error):
                exit_code = main(
                    [
                        "doctor",
                        "--registry",
                        str(registry),
                        "--project",
                        "unknown",
                    ]
                )

            self.assertEqual(exit_code, 2)
            self.assertIn("project id not found", error.getvalue())


if __name__ == "__main__":
    unittest.main()
