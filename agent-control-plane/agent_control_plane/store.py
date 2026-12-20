from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from .models import ExecutionReceipt, TaskPacket, TaskStatus, utc_text
from .policy import AuthorityPolicy


class StateConflict(RuntimeError):
    pass


class TaskStore:
    def __init__(self, path: str | Path, policy: AuthorityPolicy | None = None) -> None:
        self.path = str(path)
        self.policy = policy or AuthorityPolicy.default()
        self.connection = sqlite3.connect(self.path)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA foreign_keys = ON")

    def close(self) -> None:
        self.connection.close()

    def __enter__(self) -> "TaskStore":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def initialize(self) -> None:
        self.connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS tasks (
                task_id TEXT PRIMARY KEY,
                mission_id TEXT NOT NULL,
                idempotency_key TEXT NOT NULL UNIQUE,
                role TEXT NOT NULL,
                status TEXT NOT NULL,
                packet_json TEXT NOT NULL,
                owner TEXT,
                lease_until TEXT,
                attempts INTEGER NOT NULL DEFAULT 0,
                result_json TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                completed_at TEXT
            );
            CREATE TABLE IF NOT EXISTS events (
                event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id TEXT NOT NULL,
                event_type TEXT NOT NULL,
                actor TEXT NOT NULL,
                occurred_at TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                FOREIGN KEY(task_id) REFERENCES tasks(task_id)
            );
            CREATE TABLE IF NOT EXISTS receipts (
                receipt_id TEXT PRIMARY KEY,
                task_id TEXT NOT NULL UNIQUE,
                receipt_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY(task_id) REFERENCES tasks(task_id)
            );
            CREATE TABLE IF NOT EXISTS shadow_runs (
                run_id TEXT PRIMARY KEY,
                task_id TEXT NOT NULL,
                adapter TEXT NOT NULL,
                model TEXT,
                status TEXT NOT NULL,
                prompt_sha256 TEXT NOT NULL,
                response_json TEXT NOT NULL,
                usage_json TEXT NOT NULL,
                duration_seconds REAL NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY(task_id) REFERENCES tasks(task_id)
            );
            CREATE TABLE IF NOT EXISTS spend_reservations (
                reservation_id TEXT PRIMARY KEY,
                task_id TEXT NOT NULL,
                reserved_usd REAL NOT NULL,
                cost_usd REAL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY(task_id) REFERENCES tasks(task_id)
            );
            CREATE INDEX IF NOT EXISTS idx_tasks_status_role ON tasks(status, role, created_at);
            CREATE INDEX IF NOT EXISTS idx_events_task ON events(task_id, event_id);
            CREATE INDEX IF NOT EXISTS idx_shadow_runs_task ON shadow_runs(task_id, created_at);
            """
        )
        self.connection.commit()

    def submit(self, packet: TaskPacket, actor: str = "chief-of-staff") -> str:
        self.policy.validate(packet)
        existing = self.connection.execute(
            "SELECT task_id FROM tasks WHERE idempotency_key = ?", (packet.idempotency_key,)
        ).fetchone()
        if existing:
            return str(existing["task_id"])
        if packet.approval_required:
            status = TaskStatus.WAITING_APPROVAL
        elif packet.dependencies:
            status = TaskStatus.WAITING_DEPENDENCIES
        else:
            status = TaskStatus.READY
        now = utc_text()
        with self.connection:
            self.connection.execute(
                """INSERT INTO tasks
                (task_id, mission_id, idempotency_key, role, status, packet_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    packet.task_id, packet.mission_id, packet.idempotency_key, packet.role,
                    status.value, json.dumps(packet.to_dict(), sort_keys=True), now, now,
                ),
            )
            self._event(packet.task_id, "submitted", actor, {"status": status.value})
        return packet.task_id

    def get(self, task_id: str) -> dict[str, Any]:
        row = self.connection.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
        if row is None:
            raise KeyError(task_id)
        return self._row_to_dict(row)

    def list_tasks(self, status: TaskStatus | None = None) -> list[dict[str, Any]]:
        if status:
            rows = self.connection.execute(
                "SELECT * FROM tasks WHERE status = ? ORDER BY created_at, task_id", (status.value,)
            ).fetchall()
        else:
            rows = self.connection.execute("SELECT * FROM tasks ORDER BY created_at, task_id").fetchall()
        return [self._row_to_dict(row) for row in rows]

    def refresh_dependencies(self, actor: str = "supervisor") -> list[str]:
        promoted: list[str] = []
        waiting = self.list_tasks(TaskStatus.WAITING_DEPENDENCIES)
        with self.connection:
            for task in waiting:
                dependencies = task["packet"]["dependencies"]
                if dependencies and all(self._status_of(dep) == TaskStatus.DONE for dep in dependencies):
                    self._set_status(task["task_id"], TaskStatus.READY, actor, "dependencies_satisfied")
                    promoted.append(task["task_id"])
        return promoted

    def lease(self, role: str, owner: str, now: datetime | None = None) -> dict[str, Any] | None:
        instant = (now or datetime.now(UTC)).astimezone(UTC)
        self.connection.execute("BEGIN IMMEDIATE")
        try:
            row = self.connection.execute(
                "SELECT * FROM tasks WHERE status = ? AND role = ? ORDER BY created_at, task_id LIMIT 1",
                (TaskStatus.READY.value, role),
            ).fetchone()
            if row is None:
                self.connection.commit()
                return None
            packet = TaskPacket.from_dict(json.loads(row["packet_json"]))
            lease_until = utc_text(instant + timedelta(seconds=packet.budget.lease_seconds))
            attempts = int(row["attempts"]) + 1
            self.connection.execute(
                """UPDATE tasks SET status = ?, owner = ?, lease_until = ?, attempts = ?, updated_at = ?
                WHERE task_id = ? AND status = ?""",
                (
                    TaskStatus.LEASED.value, owner, lease_until, attempts, utc_text(instant),
                    row["task_id"], TaskStatus.READY.value,
                ),
            )
            self._event(row["task_id"], "leased", owner, {"lease_until": lease_until, "attempt": attempts})
            self.connection.commit()
        except Exception:
            self.connection.rollback()
            raise
        return self.get(str(row["task_id"]))

    def heartbeat(self, task_id: str, owner: str, now: datetime | None = None) -> None:
        task = self.get(task_id)
        self._require_owner(task, owner)
        if TaskStatus(task["status"]) not in {TaskStatus.LEASED, TaskStatus.RUNNING}:
            raise StateConflict("heartbeat requires leased or running state")
        packet = TaskPacket.from_dict(task["packet"])
        instant = (now or datetime.now(UTC)).astimezone(UTC)
        lease_until = utc_text(instant + timedelta(seconds=packet.budget.lease_seconds))
        with self.connection:
            changed = self.connection.execute(
                "UPDATE tasks SET status = ?, lease_until = ?, updated_at = ? WHERE task_id = ? AND owner = ? AND status IN (?, ?) AND lease_until > ?",
                (TaskStatus.RUNNING.value, lease_until, utc_text(instant), task_id, owner,
                 TaskStatus.LEASED.value, TaskStatus.RUNNING.value, utc_text(instant)),
            )
            if changed.rowcount != 1:
                raise StateConflict("lease expired or changed")
            self._event(task_id, "heartbeat", owner, {"lease_until": lease_until})

    def submit_result(self, task_id: str, owner: str, result: dict[str, Any]) -> None:
        task = self.get(task_id)
        self._require_owner(task, owner)
        if TaskStatus(task["status"]) not in {TaskStatus.LEASED, TaskStatus.RUNNING}:
            raise StateConflict("result requires leased or running state")
        with self.connection:
            changed = self.connection.execute(
                """UPDATE tasks SET status = ?, result_json = ?, owner = NULL, lease_until = NULL, updated_at = ?
                WHERE task_id = ? AND owner = ? AND status IN (?, ?) AND lease_until > ?""",
                (TaskStatus.VERIFYING.value, json.dumps(result, sort_keys=True), utc_text(), task_id,
                 owner, TaskStatus.LEASED.value, TaskStatus.RUNNING.value, utc_text()),
            )
            if changed.rowcount != 1:
                raise StateConflict("lease expired or changed")
            self._event(task_id, "result_submitted", owner, {"result_keys": sorted(result)})

    def record_validation(self, task_id: str, actor: str, passed: bool, checks: list[str]) -> None:
        task = self.get(task_id)
        if TaskStatus(task["status"]) != TaskStatus.VERIFYING:
            raise StateConflict("validation requires verifying state")
        target = TaskStatus.CHALLENGED if passed else TaskStatus.RESOLVING
        with self.connection:
            self._set_status(task_id, target, actor, "validation", {"passed": passed, "checks": checks})

    def record_challenge(self, task_id: str, actor: str, clear: bool, findings: list[str]) -> None:
        task = self.get(task_id)
        if TaskStatus(task["status"]) != TaskStatus.CHALLENGED:
            raise StateConflict("challenge requires challenged state")
        packet = TaskPacket.from_dict(task["packet"])
        if not clear:
            target = TaskStatus.RESOLVING
        elif packet.approval_required:
            target = TaskStatus.WAITING_APPROVAL
        else:
            target = TaskStatus.DONE
        with self.connection:
            self._set_status(task_id, target, actor, "challenge", {"clear": clear, "findings": findings})
            if target == TaskStatus.DONE:
                self._create_receipt(task_id, actor, "done", checks=findings)

    def resolve(self, task_id: str, actor: str, action: str) -> None:
        task = self.get(task_id)
        if TaskStatus(task["status"]) not in {TaskStatus.RESOLVING, TaskStatus.WAITING_APPROVAL}:
            raise StateConflict("resolve requires resolving or waiting_approval state")
        packet = TaskPacket.from_dict(task["packet"])
        if action == "retry":
            if task["attempts"] >= packet.budget.max_attempts:
                target = TaskStatus.QUARANTINED
            else:
                target = TaskStatus.READY
        elif action == "approve":
            if TaskStatus(task["status"]) != TaskStatus.WAITING_APPROVAL:
                raise StateConflict("approval cannot bypass a failed review")
            if task["result"] is not None:
                target = TaskStatus.DONE
            elif all(self._status_of(dep) == TaskStatus.DONE for dep in packet.dependencies):
                target = TaskStatus.READY
            else:
                target = TaskStatus.WAITING_DEPENDENCIES
        elif action == "quarantine":
            target = TaskStatus.QUARANTINED
        else:
            raise ValueError("action must be retry, approve, or quarantine")
        with self.connection:
            self.connection.execute(
                "UPDATE tasks SET owner = NULL, lease_until = NULL WHERE task_id = ?", (task_id,)
            )
            self._set_status(task_id, target, actor, "resolution", {"action": action})
            if target in {TaskStatus.DONE, TaskStatus.QUARANTINED}:
                self._create_receipt(task_id, actor, target.value)

    def reap_expired(self, now: datetime | None = None, actor: str = "supervisor") -> list[str]:
        instant_text = utc_text(now or datetime.now(UTC))
        rows = self.connection.execute(
            """SELECT * FROM tasks WHERE status IN (?, ?) AND lease_until IS NOT NULL AND lease_until <= ?""",
            (TaskStatus.LEASED.value, TaskStatus.RUNNING.value, instant_text),
        ).fetchall()
        changed: list[str] = []
        with self.connection:
            for row in rows:
                packet = TaskPacket.from_dict(json.loads(row["packet_json"]))
                target = TaskStatus.READY if int(row["attempts"]) < packet.budget.max_attempts else TaskStatus.QUARANTINED
                self.connection.execute(
                    "UPDATE tasks SET owner = NULL, lease_until = NULL WHERE task_id = ?", (row["task_id"],)
                )
                self._set_status(row["task_id"], target, actor, "lease_expired")
                if target == TaskStatus.QUARANTINED:
                    self._create_receipt(row["task_id"], actor, "quarantined")
                changed.append(str(row["task_id"]))
        return changed

    def events(self, task_id: str) -> list[dict[str, Any]]:
        rows = self.connection.execute(
            "SELECT * FROM events WHERE task_id = ? ORDER BY event_id", (task_id,)
        ).fetchall()
        return [
            {
                "event_id": row["event_id"], "task_id": row["task_id"],
                "event_type": row["event_type"], "actor": row["actor"],
                "occurred_at": row["occurred_at"], "payload": json.loads(row["payload_json"]),
            }
            for row in rows
        ]

    def receipt(self, task_id: str) -> dict[str, Any] | None:
        row = self.connection.execute(
            "SELECT receipt_json FROM receipts WHERE task_id = ?", (task_id,)
        ).fetchone()
        return json.loads(row["receipt_json"]) if row else None

    def reserve_spend(self, task_id: str, amount: float, budget: float) -> str:
        """Atomically reserve task-level spend; unfinished calls retain reservation."""
        if amount <= 0 or budget <= 0:
            raise ValueError("spend limits must be positive")
        self.connection.execute("BEGIN IMMEDIATE")
        try:
            self.get(task_id)
            row = self.connection.execute(
                "SELECT COALESCE(SUM(CASE WHEN status = 'settled' THEN cost_usd ELSE reserved_usd END), 0) AS total FROM spend_reservations WHERE task_id = ?",
                (task_id,),
            ).fetchone()
            if row["total"] + amount > budget + 1e-12:
                raise StateConflict("durable task spend budget exhausted")
            reservation_id = f"spend-{uuid.uuid4().hex}"
            self.connection.execute(
                "INSERT INTO spend_reservations VALUES (?, ?, ?, NULL, 'reserved', ?)",
                (reservation_id, task_id, amount, utc_text()),
            )
            self._event(task_id, "spend_reserved", "shadow-runner", {"reservation_id": reservation_id, "amount": amount})
            self.connection.commit()
            return reservation_id
        except Exception:
            self.connection.rollback()
            raise

    def settle_spend(self, reservation_id: str, cost: float) -> None:
        import math
        if isinstance(cost, bool) or not isinstance(cost, (int, float)) or not math.isfinite(cost) or cost < 0:
            raise ValueError("invalid reported cost")
        with self.connection:
            row = self.connection.execute("SELECT task_id FROM spend_reservations WHERE reservation_id = ? AND status = 'reserved'", (reservation_id,)).fetchone()
            if row is None:
                raise StateConflict("reservation missing or already settled")
            self.connection.execute("UPDATE spend_reservations SET status = 'settled', cost_usd = ? WHERE reservation_id = ?", (cost, reservation_id))
            self._event(row["task_id"], "spend_settled", "shadow-runner", {"reservation_id": reservation_id, "cost": cost})

    def record_shadow_run(
        self,
        task_id: str,
        *,
        adapter: str,
        model: str | None,
        status: str,
        prompt_sha256: str,
        response: dict[str, Any],
        usage: dict[str, Any],
        duration_seconds: float,
        actor: str = "shadow-runner",
    ) -> str:
        self.get(task_id)
        run_id = f"shadow-{uuid.uuid4().hex}"
        now = utc_text()
        with self.connection:
            self.connection.execute(
                """INSERT INTO shadow_runs
                (run_id, task_id, adapter, model, status, prompt_sha256, response_json,
                 usage_json, duration_seconds, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    run_id, task_id, adapter, model, status, prompt_sha256,
                    json.dumps(response, sort_keys=True), json.dumps(usage, sort_keys=True),
                    duration_seconds, now,
                ),
            )
            self._event(
                task_id,
                "shadow_run_recorded",
                actor,
                {"run_id": run_id, "adapter": adapter, "model": model, "status": status},
            )
        return run_id

    def shadow_runs(self, task_id: str) -> list[dict[str, Any]]:
        rows = self.connection.execute(
            "SELECT * FROM shadow_runs WHERE task_id = ? ORDER BY created_at, run_id", (task_id,)
        ).fetchall()
        results: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            response_json = item.pop("response_json")
            usage_json = item.pop("usage_json")
            item["response"] = json.loads(response_json)
            item["usage"] = json.loads(usage_json)
            results.append(item)
        return results

    def _create_receipt(self, task_id: str, actor: str, outcome: str, checks: list[str] | None = None) -> None:
        existing = self.connection.execute("SELECT 1 FROM receipts WHERE task_id = ?", (task_id,)).fetchone()
        if existing:
            return
        receipt = ExecutionReceipt(
            receipt_id=f"receipt-{uuid.uuid4().hex}", task_id=task_id, outcome=outcome,
            actor=actor, created_at=utc_text(), checks=tuple(checks or []), usage={}, artifacts=(),
        )
        self.connection.execute(
            "INSERT INTO receipts (receipt_id, task_id, receipt_json, created_at) VALUES (?, ?, ?, ?)",
            (receipt.receipt_id, task_id, json.dumps(receipt.to_dict(), sort_keys=True), receipt.created_at),
        )
        self._event(task_id, "receipt_created", actor, {"receipt_id": receipt.receipt_id, "outcome": outcome})

    def _set_status(
        self, task_id: str, target: TaskStatus, actor: str, event_type: str,
        payload: dict[str, Any] | None = None,
    ) -> None:
        completed_at = utc_text() if target in {TaskStatus.DONE, TaskStatus.QUARANTINED, TaskStatus.FAILED} else None
        self.connection.execute(
            "UPDATE tasks SET status = ?, updated_at = ?, completed_at = COALESCE(?, completed_at) WHERE task_id = ?",
            (target.value, utc_text(), completed_at, task_id),
        )
        event_payload = {"status": target.value}
        event_payload.update(payload or {})
        self._event(task_id, event_type, actor, event_payload)

    def _event(self, task_id: str, event_type: str, actor: str, payload: dict[str, Any]) -> None:
        self.connection.execute(
            "INSERT INTO events (task_id, event_type, actor, occurred_at, payload_json) VALUES (?, ?, ?, ?, ?)",
            (task_id, event_type, actor, utc_text(), json.dumps(payload, sort_keys=True)),
        )

    def _status_of(self, task_id: str) -> TaskStatus | None:
        row = self.connection.execute("SELECT status FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
        return TaskStatus(row["status"]) if row else None

    @staticmethod
    def _require_owner(task: dict[str, Any], owner: str) -> None:
        if task["owner"] != owner:
            raise StateConflict("task lease is owned by another agent")

    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        result = dict(row)
        result["packet"] = json.loads(result.pop("packet_json"))
        result_json = result.pop("result_json")
        result["result"] = json.loads(result_json) if result_json else None
        return result
