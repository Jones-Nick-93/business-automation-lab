from __future__ import annotations

import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from codex_mission_control.economics import (
    EconomicsError,
    UsageRecord,
    append_usage,
    build_economics_report,
    load_routing_policy,
    read_usage,
    route_task,
)


ROOT = Path(__file__).resolve().parents[1]


def usage(**overrides: object) -> UsageRecord:
    values: dict[str, object] = {
        "recorded_at": "2026-10-03T12:00:00+00:00",
        "task_id": "task-1",
        "goal_id": "goal-1",
        "project_id": "fixture",
        "task_kind": "implementation",
        "agent_role": "worker",
        "actor_type": "root",
        "model": "demo-efficient-model",
        "reasoning_effort": "medium",
        "uncached_input_tokens": 100,
        "cached_input_tokens": 50,
        "cache_write_tokens": 0,
        "output_tokens": 20,
        "reasoning_tokens": 5,
        "tool_calls": 2,
        "retries": 0,
        "duration_seconds": Decimal("3.5"),
        "result": "verified",
        "estimated_cost_usd": None,
    }
    values.update(overrides)
    return UsageRecord(**values)  # type: ignore[arg-type]


class RoutingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.policy = load_routing_policy(ROOT / "config" / "model-policy.toml")

    def test_routes_small_low_risk_work_to_efficient_model(self) -> None:
        decision = route_task(
            self.policy,
            task_kind="small-edit",
            complexity="low",
            risk="low",
            frequency="frequent",
            latency="interactive",
        )
        self.assertEqual(decision.rule_id, "small-bounded")
        self.assertEqual(decision.model, "demo-efficient-model")
        self.assertEqual(decision.reasoning_effort, "low")
        self.assertEqual(decision.max_agents, 0)

    def test_high_risk_model_audit_keeps_quality_floor(self) -> None:
        decision = route_task(
            self.policy,
            task_kind="model-review",
            complexity="medium",
            risk="high",
            frequency="one-off",
            latency="flexible",
        )
        self.assertEqual(decision.rule_id, "high-risk-audit")
        self.assertEqual(decision.model, "demo-review-model")
        self.assertEqual(decision.reasoning_effort, "high")

    def test_uses_explicit_safe_fallback(self) -> None:
        decision = route_task(
            self.policy,
            task_kind="unknown-kind",
            complexity="medium",
            risk="medium",
            frequency="overnight",
            latency="flexible",
        )
        self.assertEqual(decision.rule_id, "safe-fallback")

    def test_unknown_high_risk_work_keeps_quality_floor(self) -> None:
        decision = route_task(
            self.policy,
            task_kind="new-kind",
            complexity="low",
            risk="high",
            frequency="frequent",
            latency="flexible",
        )
        self.assertEqual(decision.rule_id, "high-risk-floor")
        self.assertEqual(decision.reasoning_effort, "high")


class UsageTests(unittest.TestCase):
    def test_round_trip_and_unknown_cost_stays_unknown(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            ledger = Path(temporary_directory) / "usage.jsonl"
            append_usage(ledger, usage())
            records = read_usage(ledger)
            report = build_economics_report(records)
        self.assertEqual(len(records), 1)
        self.assertEqual(report["cost_unknown_records"], 1)
        self.assertIsNone(report["known_cost_per_verified_outcome_usd"])
        self.assertIsNone(report["tokens_per_verified_outcome"])

    def test_complete_cost_coverage_emits_efficiency(self) -> None:
        report = build_economics_report(
            [
                usage(estimated_cost_usd=Decimal("0.12")),
                usage(task_id="task-2", result="failed", estimated_cost_usd=Decimal("0.08")),
            ]
        )
        self.assertEqual(report["known_estimated_cost_usd"], "0.20")
        self.assertIsNone(report["known_cost_per_verified_outcome_usd"])

    def test_rejects_double_counted_reasoning(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            with self.assertRaises(EconomicsError):
                append_usage(
                    Path(temporary_directory) / "usage.jsonl",
                    usage(output_tokens=5, reasoning_tokens=6),
                )

    def test_rejects_fractional_token_count_from_ledger(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            ledger = Path(temporary_directory) / "usage.jsonl"
            payload = usage().to_dict()
            payload["output_tokens"] = 1.5
            import json

            ledger.write_text(json.dumps(payload) + "\n", encoding="utf-8")
            with self.assertRaises(EconomicsError):
                read_usage(ledger)

    def test_multiple_agents_and_retry_count_as_one_task(self) -> None:
        report = build_economics_report([
            usage(result="failed", estimated_cost_usd=Decimal("0.10")),
            usage(actor_type="subagent", agent_role="reviewer", result="verified", estimated_cost_usd=Decimal("0.05")),
            usage(result="verified", estimated_cost_usd=Decimal("0.15")),
        ])
        self.assertEqual(report["record_count"], 3)
        self.assertEqual(report["task_count"], 1)
        self.assertEqual(report["result_counts"]["verified"], 1)
        self.assertIsNone(report["known_cost_per_verified_outcome_usd"])
        self.assertIsNone(report["tokens_per_verified_outcome"])

    def test_v3_attempts_link_actors_and_retries(self) -> None:
        first = usage(schema_version=3, attempt_id="a1", actor_id="root", usage_basis="exclusive_per_actor", usage_source="runtime", evidence_id=None, cost_basis="unknown", result="failed")
        second = usage(schema_version=3, attempt_id="a2", actor_id="root", retry_of_attempt_id="a1", usage_basis="exclusive_per_actor", usage_source="runtime", evidence_id="receipt1", cost_basis="unknown")
        child = usage(schema_version=3, attempt_id="a2", actor_id="reviewer", parent_actor_id="root", retry_of_attempt_id="a1", actor_type="subagent", usage_basis="exclusive_per_actor", usage_source="runtime", cost_basis="unknown")
        report = build_economics_report([first, second, child])
        self.assertEqual(report["attempt_count_v3"], 2)
        self.assertEqual(report["tokens_per_verified_outcome"], 510.0)
        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory) / "usage.jsonl"
            for actor in (first, second, child):
                append_usage(ledger, actor)
            self.assertEqual(build_economics_report(read_usage(ledger))["attempt_count_v3"], 2)

    def test_v3_rejects_missing_parent_retry_and_duplicates(self) -> None:
        root = usage(schema_version=3, attempt_id="a1", actor_id="root", usage_basis="exclusive_per_actor", usage_source="runtime", evidence_id="receipt1", cost_basis="unknown")
        child = usage(schema_version=3, attempt_id="a1", actor_id="child", parent_actor_id="absent", actor_type="subagent", usage_basis="exclusive_per_actor", usage_source="runtime", cost_basis="unknown")
        for records in ([root, root], [root, child], [usage(schema_version=3, attempt_id="a2", actor_id="root", retry_of_attempt_id="missing", usage_basis="exclusive_per_actor", usage_source="runtime", evidence_id="receipt1", cost_basis="unknown")]):
            with self.assertRaises(EconomicsError):
                build_economics_report(records)

    def test_v3_unknown_attribution_withholds_efficiency(self) -> None:
        record = usage(schema_version=3, attempt_id="a1", actor_id="root", usage_basis="aggregate", usage_source="runtime", evidence_id="receipt1", cost_basis="unknown")
        self.assertIsNone(build_economics_report([record])["tokens_per_verified_outcome"])

    def test_v3_requires_evidence_and_cost_provenance(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            ledger = Path(directory) / "usage.jsonl"
            for record in (usage(schema_version=3, attempt_id="a1", actor_id="root", usage_basis="exclusive_per_actor", usage_source="runtime", cost_basis="unknown"), usage(schema_version=3, attempt_id="a1", actor_id="root", usage_basis="exclusive_per_actor", usage_source="runtime", evidence_id="receipt1", cost_basis="unknown", estimated_cost_usd=Decimal("1"))):
                with self.assertRaises(EconomicsError):
                    append_usage(ledger, record)

    def test_missing_root_never_promotes_subagent_to_verified_task(self) -> None:
        report = build_economics_report([usage(actor_type="subagent", result="verified")])
        self.assertEqual(report["result_counts"]["unverified"], 1)
        self.assertEqual(report["result_counts"]["verified"], 0)

    def test_unknown_token_coverage_withholds_efficiency(self) -> None:
        report = build_economics_report([usage(cached_input_tokens=None)])
        self.assertEqual(report["token_incomplete_records"], 1)
        self.assertIsNone(report["tokens_per_verified_outcome"])
        self.assertIsNone(report["cache_read_ratio"])

    def test_legacy_zeroes_remain_ambiguous(self) -> None:
        import json

        with tempfile.TemporaryDirectory() as temporary_directory:
            ledger = Path(temporary_directory) / "usage.jsonl"
            payload = usage().to_dict()
            del payload["schema_version"]
            ledger.write_text(json.dumps(payload) + "\n", encoding="utf-8")
            record = read_usage(ledger)[0]
            report = build_economics_report([record])
        self.assertIsNone(record.cache_write_tokens)
        self.assertEqual(record.uncached_input_tokens, 100)
        self.assertEqual(report["legacy_records"], 1)
        self.assertIsNone(report["tokens_per_verified_outcome"])


if __name__ == "__main__":
    unittest.main()
