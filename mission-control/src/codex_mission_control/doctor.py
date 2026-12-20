"""Read-only project preflight."""

from __future__ import annotations

import json
import subprocess
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from .registry import Project, path_belongs_to


RECEIPT_STATUSES = frozenset({"not_run", "pass", "fail", "partial"})


@dataclass(frozen=True)
class GitStatus:
    is_worktree: bool
    branch: str | None
    dirty: bool | None
    changed_entry_count: int | None


@dataclass(frozen=True)
class RuntimeStatus:
    task_state_present: bool
    task_state_modified_utc: str | None
    check_receipt_present: bool
    check_status: str | None
    check_completed_at: str | None


@dataclass(frozen=True)
class DoctorReport:
    project_id: str
    project_name: str
    repository_class: str
    runtime: str
    deployment_target: str
    canonical_path: str
    inspected_path: str
    canonical_path_exists: bool
    inspected_path_is_canonical: bool
    check_command: str
    git: GitStatus
    runtime_evidence: RuntimeStatus
    warnings: tuple[str, ...]

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


def _run_git(path: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(path), *arguments],
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )


def inspect_git(path: Path) -> GitStatus:
    if not path.is_dir():
        return GitStatus(False, None, None, None)

    try:
        probe = _run_git(path, "rev-parse", "--is-inside-work-tree")
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return GitStatus(False, None, None, None)

    if probe.returncode != 0 or probe.stdout.strip() != "true":
        return GitStatus(False, None, None, None)

    branch_result = _run_git(path, "branch", "--show-current")
    branch = branch_result.stdout.strip() or None if branch_result.returncode == 0 else None

    status_result = _run_git(path, "status", "--porcelain")
    if status_result.returncode != 0:
        return GitStatus(True, branch, None, None)
    entries = [line for line in status_result.stdout.splitlines() if line.strip()]
    return GitStatus(True, branch, bool(entries), len(entries))


def _modified_utc(path: Path) -> str | None:
    if not path.is_file():
        return None
    return datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).isoformat()


def inspect_runtime(path: Path) -> tuple[RuntimeStatus, list[str]]:
    warnings: list[str] = []
    runtime_dir = path / ".codex" / "runtime"
    task_state = runtime_dir / "task-state.md"
    receipt = runtime_dir / "check-receipt.json"
    check_status: str | None = None
    check_completed_at: str | None = None

    if receipt.is_file():
        try:
            payload = json.loads(receipt.read_text(encoding="utf-8"))
            raw_status = payload.get("status")
            if raw_status in RECEIPT_STATUSES:
                check_status = raw_status
            else:
                warnings.append("check receipt has an invalid status")
            raw_completed_at = payload.get("completedAt")
            if isinstance(raw_completed_at, str):
                check_completed_at = raw_completed_at
        except (OSError, json.JSONDecodeError):
            warnings.append("check receipt is unreadable or invalid JSON")

    return (
        RuntimeStatus(
            task_state_present=task_state.is_file(),
            task_state_modified_utc=_modified_utc(task_state),
            check_receipt_present=receipt.is_file(),
            check_status=check_status,
            check_completed_at=check_completed_at,
        ),
        warnings,
    )


def inspect_project(project: Project, inspected_path: str | Path | None = None) -> DoctorReport:
    canonical = Path(project.canonical_path)
    inspected = Path(inspected_path).resolve() if inspected_path else canonical
    warnings: list[str] = []

    canonical_exists = canonical.is_dir()
    is_canonical = path_belongs_to(inspected, project)
    if not canonical_exists:
        warnings.append("canonical project directory does not exist")
    if not is_canonical:
        warnings.append("inspected path is outside the canonical project directory")

    git_status = inspect_git(canonical)
    if canonical_exists and not git_status.is_worktree:
        warnings.append("canonical project directory is not a Git worktree")

    runtime_status, runtime_warnings = inspect_runtime(canonical)
    warnings.extend(runtime_warnings)
    if canonical_exists and not runtime_status.task_state_present:
        warnings.append("runtime task state is missing")
    if canonical_exists and not runtime_status.check_receipt_present:
        warnings.append("verification receipt is missing")

    return DoctorReport(
        project_id=project.id,
        project_name=project.name,
        repository_class=project.repository_class,
        runtime=project.runtime,
        deployment_target=project.deployment_target,
        canonical_path=project.canonical_path,
        inspected_path=str(inspected),
        canonical_path_exists=canonical_exists,
        inspected_path_is_canonical=is_canonical,
        check_command=project.check_command,
        git=git_status,
        runtime_evidence=runtime_status,
        warnings=tuple(warnings),
    )
