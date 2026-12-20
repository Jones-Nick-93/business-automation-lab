from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from codex_mission_control.registry import (  # noqa: E402
    RegistryError,
    find_project_by_path,
    load_registry,
    path_belongs_to,
)


def registry_text(*project_tables: str) -> str:
    return "version = 1\n\n" + "\n\n".join(project_tables) + "\n"


def project_table(project_id: str, canonical_path: str, repository_class: str = "private") -> str:
    portable_path = canonical_path.replace("\\", "/")
    return f'''[[projects]]
id = "{project_id}"
name = "{project_id.title()}"
canonical_path = "{portable_path}"
repository_class = "{repository_class}"
runtime = "local-rnd"
check_command = "python scripts/check.py"
deployment_target = "none"'''


class RegistryTests(unittest.TestCase):
    def write_registry(self, directory: Path, content: str) -> Path:
        path = directory / "projects.toml"
        path.write_text(content, encoding="utf-8")
        return path

    def test_loads_valid_registry_and_resolves_nested_path(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            project_root = root / "alpha"
            project_root.mkdir()
            registry = self.write_registry(
                root, registry_text(project_table("alpha", str(project_root)))
            )

            projects = load_registry(registry)

            self.assertEqual(projects[0].id, "alpha")
            nested = project_root / "src" / "module"
            self.assertTrue(path_belongs_to(nested, projects[0]))
            self.assertEqual(find_project_by_path(projects, nested).id, "alpha")

    def test_rejects_duplicate_project_ids(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            registry = self.write_registry(
                root,
                registry_text(
                    project_table("alpha", str(root / "a")),
                    project_table("alpha", str(root / "b")),
                ),
            )
            with self.assertRaisesRegex(RegistryError, "duplicate project id"):
                load_registry(registry)

    def test_rejects_duplicate_canonical_paths(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            registry = self.write_registry(
                root,
                registry_text(
                    project_table("alpha", str(root / "same")),
                    project_table("beta", str(root / "same")),
                ),
            )
            with self.assertRaisesRegex(RegistryError, "duplicate canonical path"):
                load_registry(registry)

    def test_rejects_relative_path_and_invalid_class(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            relative_registry = self.write_registry(
                root, registry_text(project_table("alpha", "relative/path"))
            )
            with self.assertRaisesRegex(RegistryError, "must be absolute"):
                load_registry(relative_registry)

            invalid_class_registry = self.write_registry(
                root,
                registry_text(project_table("alpha", str(root / "alpha"), "secret")),
            )
            with self.assertRaisesRegex(RegistryError, "repository_class"):
                load_registry(invalid_class_registry)


if __name__ == "__main__":
    unittest.main()
