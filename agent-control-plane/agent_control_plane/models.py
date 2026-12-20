from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any


def utc_now() -> datetime:
    return datetime.now(UTC)


def utc_text(value: datetime | None = None) -> str:
    return (value or utc_now()).astimezone(UTC).isoformat().replace("+00:00", "Z")


class TaskStatus(StrEnum):
    WAITING_DEPENDENCIES = "waiting_dependencies"
    READY = "ready"
    LEASED = "leased"
    RUNNING = "running"
    VERIFYING = "verifying"
    CHALLENGED = "challenged"
    RESOLVING = "resolving"
    WAITING_APPROVAL = "waiting_approval"
    QUARANTINED = "quarantined"
    DONE = "done"
    FAILED = "failed"


TERMINAL_STATUSES = {TaskStatus.QUARANTINED, TaskStatus.DONE, TaskStatus.FAILED}


@dataclass(frozen=True)
class TaskBudget:
    max_attempts: int = 2
    lease_seconds: int = 300
    max_input_tokens: int = 0
    max_output_tokens: int = 0
    max_cost_usd: float = 0.0

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "TaskBudget":
        budget = cls(**value)
        if not 1 <= budget.max_attempts <= 5:
            raise ValueError("max_attempts must be between 1 and 5")
        if not 1 <= budget.lease_seconds <= 86400:
            raise ValueError("lease_seconds must be between 1 and 86400")
        if min(budget.max_input_tokens, budget.max_output_tokens) < 0:
            raise ValueError("token budgets cannot be negative")
        if budget.max_cost_usd < 0:
            raise ValueError("max_cost_usd cannot be negative")
        return budget


@dataclass(frozen=True)
class TaskPacket:
    packet_version: int
    task_id: str
    mission_id: str
    objective: str
    role: str
    idempotency_key: str
    dependencies: tuple[str, ...]
    sensitivity: str
    risk: str
    autonomous_allowed: bool
    approval_required: bool
    requested_actions: tuple[str, ...]
    acceptance: tuple[str, ...]
    budget: TaskBudget

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "TaskPacket":
        expected = {
            "packet_version", "task_id", "mission_id", "objective", "role",
            "idempotency_key", "dependencies", "sensitivity", "risk",
            "autonomous_allowed", "approval_required", "authority",
            "acceptance", "budget",
        }
        unknown = set(value) - expected
        missing = expected - set(value)
        if unknown:
            raise ValueError(f"unknown task packet fields: {sorted(unknown)}")
        if missing:
            raise ValueError(f"missing task packet fields: {sorted(missing)}")
        if value["packet_version"] != 1:
            raise ValueError("unsupported packet_version")
        for name in ("task_id", "mission_id", "objective", "role", "idempotency_key"):
            if not isinstance(value[name], str) or not value[name].strip():
                raise ValueError(f"{name} must be a non-empty string")
        if value["role"] not in {"worker", "validator", "challenger", "resolver", "senior"}:
            raise ValueError("unsupported role")
        if value["sensitivity"] not in {"public", "sanitized", "private"}:
            raise ValueError("unsupported sensitivity")
        if value["risk"] not in {"low", "medium", "high", "critical"}:
            raise ValueError("unsupported risk")
        authority = value["authority"]
        if set(authority) != {"requested_actions"}:
            raise ValueError("authority must contain only requested_actions")
        dependencies = tuple(value["dependencies"])
        actions = tuple(authority["requested_actions"])
        acceptance = tuple(value["acceptance"])
        if len(dependencies) != len(set(dependencies)):
            raise ValueError("dependencies must be unique")
        if value["task_id"] in dependencies:
            raise ValueError("task cannot depend on itself")
        if not acceptance or any(not str(item).strip() for item in acceptance):
            raise ValueError("acceptance must contain non-empty checks")
        if len(actions) != len(set(actions)):
            raise ValueError("requested_actions must be unique")
        return cls(
            packet_version=1,
            task_id=value["task_id"],
            mission_id=value["mission_id"],
            objective=value["objective"],
            role=value["role"],
            idempotency_key=value["idempotency_key"],
            dependencies=dependencies,
            sensitivity=value["sensitivity"],
            risk=value["risk"],
            autonomous_allowed=bool(value["autonomous_allowed"]),
            approval_required=bool(value["approval_required"]),
            requested_actions=actions,
            acceptance=acceptance,
            budget=TaskBudget.from_dict(value["budget"]),
        )

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["dependencies"] = list(self.dependencies)
        result["authority"] = {"requested_actions": list(self.requested_actions)}
        result.pop("requested_actions")
        result["acceptance"] = list(self.acceptance)
        return result


@dataclass(frozen=True)
class ExecutionReceipt:
    receipt_id: str
    task_id: str
    outcome: str
    actor: str
    created_at: str
    checks: tuple[str, ...] = field(default_factory=tuple)
    usage: dict[str, int | float | str] = field(default_factory=dict)
    artifacts: tuple[str, ...] = field(default_factory=tuple)
    receipt_version: int = 1

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["checks"] = list(self.checks)
        result["artifacts"] = list(self.artifacts)
        return result
