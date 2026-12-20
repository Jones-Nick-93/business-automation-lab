from __future__ import annotations

from collections import Counter
from datetime import datetime
from typing import Any

from .models import TaskStatus
from .store import TaskStore


class Supervisor:
    """Deterministic maintenance and prompt generation; never dispatches providers."""

    def __init__(self, store: TaskStore) -> None:
        self.store = store

    def tick(self, now: datetime | None = None) -> dict[str, Any]:
        expired = self.store.reap_expired(now=now)
        promoted = self.store.refresh_dependencies()
        directives: list[dict[str, Any]] = []
        mapping = {
            TaskStatus.READY: "dispatch",
            TaskStatus.VERIFYING: "validate",
            TaskStatus.CHALLENGED: "challenge",
            TaskStatus.RESOLVING: "resolve",
            TaskStatus.WAITING_APPROVAL: "escalate",
        }
        for task in self.store.list_tasks():
            status = TaskStatus(task["status"])
            if status not in mapping:
                continue
            directives.append({
                "kind": mapping[status],
                "task_id": task["task_id"],
                "role": self._role_for(status, task["packet"]["role"]),
                "objective": task["packet"]["objective"],
                "approval_required": task["packet"]["approval_required"],
                "prompt": self._task_prompt(task, mapping[status]),
            })
        return {
            "provider_dispatch_enabled": self.store.policy.provider_dispatch_enabled,
            "expired": expired,
            "promoted": promoted,
            "directives": directives,
        }

    def chief_of_staff_prompt(self) -> str:
        tasks = self.store.list_tasks()
        counts = Counter(task["status"] for task in tasks)
        tick = self.tick()
        lines = [
            "You are the Chief of Staff operating inside the approved mission ledger.",
            "Do not invent unrelated missions, expand authority, increase budgets, weaken checks, or dispatch providers.",
            "Use only the task directives below. Prefer compact evidence references over transcript replay.",
            f"Task counts: {dict(sorted(counts.items()))}",
            f"Provider dispatch enabled: {tick['provider_dispatch_enabled']}",
            "Directives:",
        ]
        for directive in tick["directives"]:
            lines.append(
                f"- {directive['kind']} {directive['task_id']} as {directive['role']}: {directive['objective']}"
            )
        if not tick["directives"]:
            lines.append("- No actionable work. Remain idle and report no-op.")
        lines.append("Return structured decisions only; stop at every approval gate.")
        return "\n".join(lines)

    @staticmethod
    def _role_for(status: TaskStatus, packet_role: str) -> str:
        return {
            TaskStatus.READY: packet_role,
            TaskStatus.VERIFYING: "validator",
            TaskStatus.CHALLENGED: "challenger",
            TaskStatus.RESOLVING: "resolver",
            TaskStatus.WAITING_APPROVAL: "senior",
        }[status]

    @staticmethod
    def _task_prompt(task: dict[str, Any], kind: str) -> str:
        packet = task["packet"]
        return (
            f"Action: {kind}\n"
            f"Task: {task['task_id']}\n"
            f"Objective: {packet['objective']}\n"
            f"Acceptance: {packet['acceptance']}\n"
            f"Requested actions: {packet['authority']['requested_actions']}\n"
            f"Risk: {packet['risk']} | Sensitivity: {packet['sensitivity']}\n"
            "Stay within the packet, cite evidence, and return structured output."
        )
