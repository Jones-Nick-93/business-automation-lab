from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path

from .models import TaskPacket


@dataclass(frozen=True)
class AuthorityPolicy:
    provider_dispatch_enabled: bool
    shadow_provider_calls_enabled: bool
    max_autonomous_attempts: int
    autonomous_actions: frozenset[str]
    approval_required_actions: frozenset[str]
    denied_actions: frozenset[str]

    @classmethod
    def from_toml(cls, path: Path) -> "AuthorityPolicy":
        with path.open("rb") as handle:
            data = tomllib.load(handle)
        if data.get("version") != 1:
            raise ValueError("unsupported authority policy version")
        return cls(
            provider_dispatch_enabled=bool(data["provider_dispatch_enabled"]),
            shadow_provider_calls_enabled=bool(data.get("shadow_provider_calls_enabled", False)),
            max_autonomous_attempts=int(data["max_autonomous_attempts"]),
            autonomous_actions=frozenset(data["autonomous_actions"]),
            approval_required_actions=frozenset(data["approval_required_actions"]),
            denied_actions=frozenset(data["denied_actions"]),
        )

    @classmethod
    def default(cls) -> "AuthorityPolicy":
        return cls(
            provider_dispatch_enabled=False,
            shadow_provider_calls_enabled=False,
            max_autonomous_attempts=3,
            autonomous_actions=frozenset({
                "read_supplied_artifacts", "external_read_only_research",
                "produce_structured_output", "run_approved_check", "summarize_output",
            }),
            approval_required_actions=frozenset({
                "modify_code", "install_dependency", "deploy", "restart_service",
                "modify_secret", "change_schema", "merge", "publish", "send_message",
                "execute_payment", "move_money",
            }),
            denied_actions=frozenset({
                "grant_own_permissions", "increase_own_budget",
                "weaken_validation", "bypass_approval",
            }),
        )

    def validate(self, packet: TaskPacket) -> None:
        requested = set(packet.requested_actions)
        denied = requested & self.denied_actions
        if denied:
            raise PermissionError(f"denied actions requested: {sorted(denied)}")
        unknown = requested - self.autonomous_actions - self.approval_required_actions
        if unknown:
            raise PermissionError(f"unclassified actions requested: {sorted(unknown)}")
        gated = requested & self.approval_required_actions
        if packet.autonomous_allowed and gated:
            raise PermissionError(f"approval-required actions cannot be autonomous: {sorted(gated)}")
        if packet.autonomous_allowed and packet.risk in {"high", "critical"}:
            raise PermissionError("high and critical risk tasks cannot be autonomous")
        if packet.autonomous_allowed and packet.budget.max_attempts > self.max_autonomous_attempts:
            raise PermissionError("autonomous retry budget exceeds policy")
        if gated and not packet.approval_required:
            raise PermissionError("approval_required must be true for gated actions")
