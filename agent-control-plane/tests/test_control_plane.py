from __future__ import annotations

import json
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

from agent_control_plane.models import TaskPacket, TaskStatus
from agent_control_plane.policy import AuthorityPolicy
from agent_control_plane.store import StateConflict, TaskStore
from agent_control_plane.supervisor import Supervisor


ROOT = Path(__file__).resolve().parents[1]


def packet_dict(task_id: str = "task-1", **updates: object) -> dict[str, object]:
    value = json.loads((ROOT / "fixtures" / "synthetic-task.json").read_text(encoding="utf-8"))
    value["task_id"] = task_id
    value["idempotency_key"] = f"{task_id}-key"
    value.update(updates)
    return value


class ControlPlaneTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.store = TaskStore(Path(self.temp.name) / "test.sqlite3", AuthorityPolicy.default())
        self.store.initialize()

    def tearDown(self) -> None:
        self.store.close()
        self.temp.cleanup()

    def test_complete_lifecycle_creates_receipt(self) -> None:
        packet = TaskPacket.from_dict(packet_dict())
        self.store.submit(packet)
        leased = self.store.lease("worker", "worker-1")
        self.assertEqual(leased["status"], TaskStatus.LEASED.value)
        self.store.heartbeat(packet.task_id, "worker-1")
        self.store.submit_result(packet.task_id, "worker-1", {"answer": 42})
        self.assertIsNone(self.store.get(packet.task_id)["owner"])
        self.store.record_validation(packet.task_id, "validator-1", True, ["schema"])
        self.store.record_challenge(packet.task_id, "challenger-1", True, ["clear"])
        self.assertEqual(self.store.get(packet.task_id)["status"], TaskStatus.DONE.value)
        self.assertEqual(self.store.receipt(packet.task_id)["outcome"], "done")

    def test_submission_is_idempotent(self) -> None:
        packet = TaskPacket.from_dict(packet_dict())
        self.assertEqual(self.store.submit(packet), self.store.submit(packet))
        self.assertEqual(len(self.store.list_tasks()), 1)

    def test_spend_reservation_survives_and_caps_retries(self) -> None:
        self.store.submit(TaskPacket.from_dict(packet_dict()))
        first = self.store.reserve_spend("task-1", 0.01, 0.02)
        self.store.reserve_spend("task-1", 0.01, 0.02)
        with self.assertRaises(StateConflict):
            self.store.reserve_spend("task-1", 0.01, 0.02)
        self.store.settle_spend(first, 0.002)
        self.store.reserve_spend("task-1", 0.008, 0.02)

    def test_wrong_owner_cannot_submit_result(self) -> None:
        packet = TaskPacket.from_dict(packet_dict())
        self.store.submit(packet)
        self.store.lease("worker", "worker-1")
        with self.assertRaises(StateConflict):
            self.store.submit_result(packet.task_id, "worker-2", {"answer": 42})

    def test_expired_worker_cannot_submit_before_reaper(self) -> None:
        self.store.submit(TaskPacket.from_dict(packet_dict()))
        self.store.lease("worker", "worker-1", now=datetime(2020, 1, 1, tzinfo=UTC))
        with self.assertRaises(StateConflict):
            self.store.submit_result("task-1", "worker-1", {"answer": 42})

    def test_failed_review_cannot_be_approved_as_complete(self) -> None:
        self.store.submit(TaskPacket.from_dict(packet_dict()))
        self.store.lease("worker", "worker")
        self.store.submit_result("task-1", "worker", {"answer": 42})
        self.store.record_validation("task-1", "validator", False, ["failed"])
        with self.assertRaises(StateConflict):
            self.store.resolve("task-1", "agent", "approve")

    def test_expired_lease_requeues_with_budget(self) -> None:
        packet = TaskPacket.from_dict(packet_dict())
        self.store.submit(packet)
        start = datetime(2026, 1, 1, tzinfo=UTC)
        self.store.lease("worker", "worker-1", now=start)
        self.store.reap_expired(now=start + timedelta(seconds=301))
        self.assertEqual(self.store.get(packet.task_id)["status"], TaskStatus.READY.value)

    def test_expired_final_attempt_quarantines(self) -> None:
        data = packet_dict()
        data["budget"]["max_attempts"] = 1
        packet = TaskPacket.from_dict(data)
        self.store.submit(packet)
        start = datetime(2026, 1, 1, tzinfo=UTC)
        self.store.lease("worker", "worker-1", now=start)
        self.store.reap_expired(now=start + timedelta(seconds=301))
        self.assertEqual(self.store.get(packet.task_id)["status"], TaskStatus.QUARANTINED.value)
        self.assertEqual(self.store.receipt(packet.task_id)["outcome"], "quarantined")

    def test_dependency_promotes_only_after_success(self) -> None:
        parent = TaskPacket.from_dict(packet_dict("parent"))
        child = TaskPacket.from_dict(packet_dict("child", dependencies=["parent"]))
        self.store.submit(parent)
        self.store.submit(child)
        self.assertEqual(self.store.get("child")["status"], TaskStatus.WAITING_DEPENDENCIES.value)
        self.store.lease("worker", "worker")
        self.store.submit_result("parent", "worker", {"ok": True})
        self.store.record_validation("parent", "validator", True, [])
        self.store.record_challenge("parent", "challenger", True, [])
        self.assertEqual(self.store.refresh_dependencies(), ["child"])
        self.assertEqual(self.store.get("child")["status"], TaskStatus.READY.value)

    def test_high_risk_cannot_be_autonomous(self) -> None:
        packet = TaskPacket.from_dict(packet_dict(risk="high"))
        with self.assertRaises(PermissionError):
            self.store.submit(packet)

    def test_approval_action_cannot_be_autonomous(self) -> None:
        data = packet_dict()
        data["authority"]["requested_actions"] = ["deploy"]
        data["approval_required"] = True
        packet = TaskPacket.from_dict(data)
        with self.assertRaises(PermissionError):
            self.store.submit(packet)

    def test_approval_required_stops_before_execution(self) -> None:
        data = packet_dict()
        data["authority"]["requested_actions"] = ["deploy"]
        data["autonomous_allowed"] = False
        data["approval_required"] = True
        packet = TaskPacket.from_dict(data)
        self.store.submit(packet)
        self.assertEqual(self.store.get(packet.task_id)["status"], TaskStatus.WAITING_APPROVAL.value)
        self.assertIsNone(self.store.lease("worker", "worker"))
        self.store.resolve(packet.task_id, "human-approver", "approve")
        self.assertEqual(self.store.get(packet.task_id)["status"], TaskStatus.READY.value)

    def test_denied_action_is_always_rejected(self) -> None:
        data = packet_dict()
        data["authority"]["requested_actions"] = ["grant_own_permissions"]
        data["autonomous_allowed"] = False
        data["approval_required"] = True
        packet = TaskPacket.from_dict(data)
        with self.assertRaises(PermissionError):
            self.store.submit(packet)

    def test_supervisor_emits_directive_without_dispatch(self) -> None:
        self.store.submit(TaskPacket.from_dict(packet_dict()))
        result = Supervisor(self.store).tick()
        self.assertFalse(result["provider_dispatch_enabled"])
        self.assertEqual(result["directives"][0]["kind"], "dispatch")

    def test_chief_of_staff_prompt_is_bounded(self) -> None:
        self.store.submit(TaskPacket.from_dict(packet_dict()))
        prompt = Supervisor(self.store).chief_of_staff_prompt()
        self.assertIn("Do not invent unrelated missions", prompt)
        self.assertIn("Provider dispatch enabled: False", prompt)
        self.assertLess(len(prompt), 2000)

    def test_failed_validation_routes_to_resolver(self) -> None:
        packet = TaskPacket.from_dict(packet_dict())
        self.store.submit(packet)
        self.store.lease("worker", "worker")
        self.store.submit_result(packet.task_id, "worker", {"answer": 42})
        self.store.record_validation(packet.task_id, "validator", False, ["schema failed"])
        directive = Supervisor(self.store).tick()["directives"][0]
        self.assertEqual(directive["kind"], "resolve")
        self.assertEqual(directive["role"], "resolver")

    def test_shadow_result_is_append_only_and_does_not_advance_task(self) -> None:
        packet = TaskPacket.from_dict(packet_dict())
        self.store.submit(packet)
        run_id = self.store.record_shadow_run(
            packet.task_id,
            adapter="synthetic-adapter",
            model="fake/model",
            status="completed",
            prompt_sha256="0" * 64,
            response={"candidate": {"status": "blocked"}},
            usage={"input_tokens": 10},
            duration_seconds=0.1,
        )
        self.assertTrue(run_id.startswith("shadow-"))
        self.assertEqual(self.store.get(packet.task_id)["status"], TaskStatus.READY.value)
        self.assertEqual(len(self.store.shadow_runs(packet.task_id)), 1)




if __name__ == "__main__":
    unittest.main()
