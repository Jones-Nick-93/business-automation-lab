"""Command-line interface for Codex Mission Control."""

from __future__ import annotations

import argparse
import json
import sys
from decimal import Decimal
from pathlib import Path

from .doctor import DoctorReport, inspect_project
from .economics import (
    EconomicsError,
    UsageRecord,
    append_usage,
    build_economics_report,
    decimal_value,
    load_routing_policy,
    read_usage,
    route_task,
    utc_now,
)
from .goals import GoalError, GoalSpec, create_goal_packet, render_native_goal
from .registry import (
    RegistryError,
    find_project_by_id,
    find_project_by_path,
    load_registry,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="codexctl")
    subparsers = parser.add_subparsers(dest="command", required=True)
    doctor = subparsers.add_parser("doctor", help="inspect safe project metadata")
    doctor.add_argument("--registry", required=True, type=Path)
    doctor.add_argument("--project", help="stable project ID")
    doctor.add_argument(
        "--path",
        type=Path,
        help="working path to resolve or compare; defaults to the current directory",
    )
    doctor.add_argument("--json", action="store_true", dest="as_json")
    new_goal = subparsers.add_parser("new-goal", help="create a bounded Goal packet")
    new_goal.add_argument("--slug", required=True)
    new_goal.add_argument("--title", required=True)
    new_goal.add_argument("--outcome", required=True)
    new_goal.add_argument("--verification", required=True)
    new_goal.add_argument("--constraint", action="append", default=[])
    new_goal.add_argument("--boundary", action="append", default=[])
    new_goal.add_argument("--iteration-policy")
    new_goal.add_argument("--blocked-condition")
    new_goal.add_argument("--output-root", type=Path, default=Path("goals"))
    goal_command = subparsers.add_parser(
        "goal-command", help="render a native /goal command from GOAL.md"
    )
    goal_command.add_argument("--goal", required=True, type=Path)
    route = subparsers.add_parser("route-task", help="recommend a bounded model route")
    route.add_argument("--policy", type=Path, default=Path("config/model-policy.toml"))
    route.add_argument("--task-kind", required=True)
    route.add_argument("--complexity", required=True, choices=("low", "medium", "high"))
    route.add_argument("--risk", required=True, choices=("low", "medium", "high"))
    route.add_argument(
        "--frequency", default="one-off", choices=("one-off", "frequent", "overnight")
    )
    route.add_argument("--latency", default="interactive", choices=("interactive", "flexible"))
    route.add_argument("--json", action="store_true", dest="as_json")
    usage = subparsers.add_parser("record-usage", help="append a privacy-safe usage record")
    usage.add_argument("--ledger", type=Path, default=Path(".codex/economics/usage.jsonl"))
    usage.add_argument("--task-id", required=True)
    usage.add_argument("--goal-id")
    usage.add_argument("--project-id", required=True)
    usage.add_argument("--task-kind", required=True)
    usage.add_argument("--agent-role", required=True)
    usage.add_argument("--actor-type", required=True, choices=("root", "subagent"))
    usage.add_argument("--model", required=True)
    usage.add_argument("--reasoning-effort", required=True)
    usage.add_argument("--uncached-input-tokens", type=int)
    usage.add_argument("--cached-input-tokens", type=int)
    usage.add_argument("--cache-write-tokens", type=int)
    usage.add_argument("--output-tokens", type=int)
    usage.add_argument("--reasoning-tokens", type=int)
    usage.add_argument("--tool-calls", type=int, default=0)
    usage.add_argument("--retries", type=int, default=0)
    usage.add_argument("--duration-seconds", default="0")
    usage.add_argument("--result", required=True, choices=("verified", "partial", "failed", "unverified"))
    usage.add_argument("--estimated-cost-usd")
    usage.add_argument("--attempt-id")
    usage.add_argument("--actor-id")
    usage.add_argument("--parent-actor-id")
    usage.add_argument("--retry-of-attempt-id")
    usage.add_argument("--usage-basis", choices=("exclusive_per_actor", "aggregate", "unknown"))
    usage.add_argument("--usage-source")
    usage.add_argument("--evidence-id")
    usage.add_argument("--cost-basis", choices=("metered_api_estimate", "subscription_non_marginal", "unknown"))
    economics = subparsers.add_parser(
        "economics-report", help="summarize model attribution and outcome economics"
    )
    economics.add_argument("--ledger", type=Path, default=Path(".codex/economics/usage.jsonl"))
    economics.add_argument("--json", action="store_true", dest="as_json")
    return parser


def _format_optional(value: object) -> str:
    if value is None:
        return "UNKNOWN"
    if isinstance(value, bool):
        return "yes" if value else "no"
    return str(value)


def format_report(report: DoctorReport) -> str:
    lines = [
        f"Project: {report.project_name} ({report.project_id})",
        f"Repository class: {report.repository_class}",
        f"Runtime: {report.runtime}",
        f"Deployment target: {report.deployment_target}",
        f"Canonical path: {report.canonical_path}",
        f"Inspected path: {report.inspected_path}",
        f"Canonical directory exists: {_format_optional(report.canonical_path_exists)}",
        f"Inspected path is canonical: {_format_optional(report.inspected_path_is_canonical)}",
        f"Git worktree: {_format_optional(report.git.is_worktree)}",
        f"Branch: {_format_optional(report.git.branch)}",
        f"Dirty: {_format_optional(report.git.dirty)}",
        f"Changed entries: {_format_optional(report.git.changed_entry_count)}",
        f"Task state present: {_format_optional(report.runtime_evidence.task_state_present)}",
        f"Check receipt present: {_format_optional(report.runtime_evidence.check_receipt_present)}",
        f"Last check status: {_format_optional(report.runtime_evidence.check_status)}",
        f"Last check time: {_format_optional(report.runtime_evidence.check_completed_at)}",
        f"Configured check: {report.check_command}",
    ]
    if report.warnings:
        lines.append("Warnings:")
        lines.extend(f"- {warning}" for warning in report.warnings)
    else:
        lines.append("Warnings: none")
    return "\n".join(lines)


def format_route(decision: dict[str, object]) -> str:
    triggers = ", ".join(str(value) for value in decision["escalation_triggers"])
    return "\n".join(
        [
            f"Route: {decision['rule_id']}",
            f"Model: {decision['model']}",
            f"Reasoning effort: {decision['reasoning_effort']}",
            f"Maximum subagents: {decision['max_agents']}",
            f"Maximum retries: {decision['max_retries']}",
            f"Verification required: {'yes' if decision['verification_required'] else 'no'}",
            f"Escalate on: {triggers}",
            f"Why: {decision['rationale']}",
        ]
    )


def format_economics(report: dict[str, object]) -> str:
    totals = report["totals"]
    results = report["result_counts"]
    assert isinstance(totals, dict) and isinstance(results, dict)
    return "\n".join(
        [
            f"Records: {report['record_count']}",
            f"Tasks: {report['task_count']}",
            f"Verified tasks: {results['verified']}",
            f"Failed tasks: {results['failed']}",
            f"Token records with incomplete coverage: {report['token_incomplete_records']}",
            f"Observed uncached input tokens: {totals['uncached_input_tokens']}",
            f"Observed cached input tokens: {totals['cached_input_tokens']}",
            f"Observed output tokens: {totals['output_tokens']}",
            f"Cache read ratio: {_format_optional(report['cache_read_ratio'])}",
            f"Known estimated cost (USD): {report['known_estimated_cost_usd']}",
            f"Records with unknown cost: {report['cost_unknown_records']}",
            "Cost per verified outcome (complete coverage only): "
            f"{_format_optional(report['known_cost_per_verified_outcome_usd'])}",
            f"Tokens per verified outcome: {_format_optional(report['tokens_per_verified_outcome'])}",
        ]
    )


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "new-goal":
        defaults = GoalSpec(slug="placeholder", title="x", outcome="x", verification="x")
        spec = GoalSpec(
            slug=args.slug,
            title=args.title,
            outcome=args.outcome,
            verification=args.verification,
            constraints=tuple(args.constraint),
            boundaries=tuple(args.boundary),
            iteration_policy=args.iteration_policy or defaults.iteration_policy,
            blocked_condition=args.blocked_condition or defaults.blocked_condition,
        )
        try:
            created = create_goal_packet(args.output_root, spec)
        except (GoalError, OSError) as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2
        print(created)
        return 0

    if args.command == "goal-command":
        try:
            print(render_native_goal(args.goal))
        except (GoalError, OSError) as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2
        return 0

    if args.command == "route-task":
        try:
            decision = route_task(
                load_routing_policy(args.policy),
                task_kind=args.task_kind,
                complexity=args.complexity,
                risk=args.risk,
                frequency=args.frequency,
                latency=args.latency,
            ).to_dict()
        except EconomicsError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2
        print(json.dumps(decision, indent=2, sort_keys=True) if args.as_json else format_route(decision))
        return 0

    if args.command == "record-usage":
        try:
            record = UsageRecord(
                recorded_at=utc_now(),
                task_id=args.task_id,
                goal_id=args.goal_id,
                project_id=args.project_id,
                task_kind=args.task_kind,
                agent_role=args.agent_role,
                actor_type=args.actor_type,
                model=args.model,
                reasoning_effort=args.reasoning_effort,
                uncached_input_tokens=args.uncached_input_tokens,
                cached_input_tokens=args.cached_input_tokens,
                cache_write_tokens=args.cache_write_tokens,
                output_tokens=args.output_tokens,
                reasoning_tokens=args.reasoning_tokens,
                tool_calls=args.tool_calls,
                retries=args.retries,
                duration_seconds=decimal_value(args.duration_seconds, "duration_seconds"),
                result=args.result,
                estimated_cost_usd=(
                    decimal_value(args.estimated_cost_usd, "estimated_cost_usd")
                    if args.estimated_cost_usd is not None
                    else None
                ),
                schema_version=3 if any((args.attempt_id, args.actor_id, args.parent_actor_id, args.retry_of_attempt_id, args.usage_basis, args.usage_source, args.evidence_id, args.cost_basis)) else 2,
                attempt_id=args.attempt_id, actor_id=args.actor_id, parent_actor_id=args.parent_actor_id,
                retry_of_attempt_id=args.retry_of_attempt_id, usage_basis=args.usage_basis,
                usage_source=args.usage_source, evidence_id=args.evidence_id, cost_basis=args.cost_basis,
            )
            append_usage(args.ledger, record)
        except (EconomicsError, OSError) as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2
        print(f"Recorded usage: {args.task_id}")
        return 0

    if args.command == "economics-report":
        try:
            report = build_economics_report(read_usage(args.ledger))
        except (EconomicsError, OSError) as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2
        print(json.dumps(report, indent=2, sort_keys=True) if args.as_json else format_economics(report))
        return 0

    try:
        projects = load_registry(args.registry)
        requested_path = (args.path or Path.cwd()).resolve()
        project = (
            find_project_by_id(projects, args.project)
            if args.project
            else find_project_by_path(projects, requested_path)
        )
        report = inspect_project(project, requested_path)
    except RegistryError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    if args.as_json:
        print(json.dumps(report.to_dict(), indent=2, sort_keys=True))
    else:
        print(format_report(report))
    return 0
