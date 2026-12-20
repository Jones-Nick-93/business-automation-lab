"""Canonical project registry parsing and validation."""

from __future__ import annotations

import ntpath
import os
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath


PROJECT_ID_PATTERN = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
REPOSITORY_CLASSES = frozenset({"private", "public", "sanitizing"})


class RegistryError(ValueError):
    """Raised when the registry is invalid or a project cannot be resolved."""


@dataclass(frozen=True)
class Project:
    id: str
    name: str
    canonical_path: str
    repository_class: str
    runtime: str
    check_command: str
    deployment_target: str


def _is_absolute_path(value: str) -> bool:
    return PureWindowsPath(value).is_absolute() or PurePosixPath(value).is_absolute()


def normalize_path(value: str | os.PathLike[str]) -> str:
    """Normalize a path for stable comparisons without requiring it to exist."""

    raw = os.fspath(value)
    if PureWindowsPath(raw).is_absolute():
        return ntpath.normcase(ntpath.normpath(raw.replace("/", "\\")))
    return os.path.normcase(os.path.normpath(os.path.abspath(raw)))


def _required_string(record: dict[str, object], field: str, project_index: int) -> str:
    value = record.get(field)
    if not isinstance(value, str) or not value.strip():
        raise RegistryError(f"project #{project_index}: '{field}' must be a non-empty string")
    return value.strip()


def load_registry(path: str | os.PathLike[str]) -> tuple[Project, ...]:
    registry_path = Path(path)
    try:
        data = tomllib.loads(registry_path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise RegistryError(f"registry not found: {registry_path}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise RegistryError(f"invalid TOML registry: {exc}") from exc

    if data.get("version") != 1:
        raise RegistryError("registry version must be 1")

    raw_projects = data.get("projects")
    if not isinstance(raw_projects, list) or not raw_projects:
        raise RegistryError("registry must contain at least one [[projects]] entry")

    projects: list[Project] = []
    seen_ids: set[str] = set()
    seen_paths: set[str] = set()

    for index, raw_record in enumerate(raw_projects, start=1):
        if not isinstance(raw_record, dict):
            raise RegistryError(f"project #{index}: entry must be a table")

        project_id = _required_string(raw_record, "id", index)
        if not PROJECT_ID_PATTERN.fullmatch(project_id):
            raise RegistryError(
                f"project #{index}: id must be a lowercase hyphenated slug"
            )
        if project_id in seen_ids:
            raise RegistryError(f"duplicate project id: {project_id}")

        canonical_path = _required_string(raw_record, "canonical_path", index)
        if not _is_absolute_path(canonical_path):
            raise RegistryError(
                f"project '{project_id}': canonical_path must be absolute"
            )
        normalized_path = normalize_path(canonical_path)
        if normalized_path in seen_paths:
            raise RegistryError(f"duplicate canonical path: {canonical_path}")

        repository_class = _required_string(raw_record, "repository_class", index)
        if repository_class not in REPOSITORY_CLASSES:
            allowed = ", ".join(sorted(REPOSITORY_CLASSES))
            raise RegistryError(
                f"project '{project_id}': repository_class must be one of {allowed}"
            )

        project = Project(
            id=project_id,
            name=_required_string(raw_record, "name", index),
            canonical_path=canonical_path,
            repository_class=repository_class,
            runtime=_required_string(raw_record, "runtime", index),
            check_command=_required_string(raw_record, "check_command", index),
            deployment_target=_required_string(raw_record, "deployment_target", index),
        )
        projects.append(project)
        seen_ids.add(project_id)
        seen_paths.add(normalized_path)

    return tuple(projects)


def find_project_by_id(projects: tuple[Project, ...], project_id: str) -> Project:
    for project in projects:
        if project.id == project_id:
            return project
    raise RegistryError(f"project id not found: {project_id}")


def path_belongs_to(path: str | os.PathLike[str], project: Project) -> bool:
    candidate = normalize_path(path)
    canonical = normalize_path(project.canonical_path)
    try:
        return os.path.commonpath((candidate, canonical)) == canonical
    except ValueError:
        return False


def find_project_by_path(
    projects: tuple[Project, ...], path: str | os.PathLike[str]
) -> Project:
    matches = [project for project in projects if path_belongs_to(path, project)]
    if not matches:
        raise RegistryError(f"no canonical project contains path: {path}")
    return max(matches, key=lambda project: len(normalize_path(project.canonical_path)))
