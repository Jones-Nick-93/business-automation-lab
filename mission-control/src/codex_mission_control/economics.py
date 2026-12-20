"""Deterministic model routing and privacy-safe usage economics."""

from __future__ import annotations

import json
import re
import tomllib
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any


LEVELS = frozenset({"low", "medium", "high"})
FREQUENCIES = frozenset({"one-off", "frequent", "overnight"})
LATENCIES = frozenset({"interactive", "flexible"})
RESULTS = frozenset({"verified", "partial", "failed", "unverified"})
ACTOR_TYPES = frozenset({"root", "subagent"})


class EconomicsError(ValueError):
    """Raised when policy or usage data violates the local contract."""


@dataclass(frozen=True)
class RouteRule:
    id: str
    task_kinds: tuple[str, ...]
    complexities: tuple[str, ...]
    risks: tuple[str, ...]
    frequencies: tuple[str, ...]
    latencies: tuple[str, ...]
    model: str
    reasoning_effort: str
    max_agents: int
    max_retries: int
    verification_required: bool
    escalation_triggers: tuple[str, ...]


@dataclass(frozen=True)
class RoutingPolicy:
    version: int
    rules: tuple[RouteRule, ...]


@dataclass(frozen=True)
class RouteDecision:
    rule_id: str
    model: str
    reasoning_effort: str
    max_agents: int
    max_retries: int
    verification_required: bool
    escalation_triggers: tuple[str, ...]
    rationale: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class UsageRecord:
    recorded_at: str
    task_id: str
    goal_id: str | None
    project_id: str
    task_kind: str
    agent_role: str
    actor_type: str
    model: str
    reasoning_effort: str
    uncached_input_tokens: int | None
    cached_input_tokens: int | None
    cache_write_tokens: int | None
    output_tokens: int | None
    reasoning_tokens: int | None
    tool_calls: int
    retries: int
    duration_seconds: Decimal
    result: str
    estimated_cost_usd: Decimal | None
    schema_version: int = 2
    attempt_id: str | None = None
    actor_id: str | None = None
    parent_actor_id: str | None = None
    retry_of_attempt_id: str | None = None
    usage_basis: str | None = None
    usage_source: str | None = None
    evidence_id: str | None = None
    cost_basis: str | None = None

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        if self.schema_version < 3:
            for field in ("attempt_id", "actor_id", "parent_actor_id", "retry_of_attempt_id", "usage_basis", "usage_source", "evidence_id", "cost_basis"):
                payload.pop(field)
        payload["duration_seconds"] = str(self.duration_seconds)
        payload["estimated_cost_usd"] = (
            str(self.estimated_cost_usd)
            if self.estimated_cost_usd is not None
            else None
        )
        return payload


def _string_tuple(value: object, field: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not value or not all(isinstance(v, str) for v in value):
        raise EconomicsError(f"{field} must be a non-empty string array")
    return tuple(value)


def _positive_int(value: object, field: str, *, allow_zero: bool = True) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise EconomicsError(f"{field} must be an integer")
    minimum = 0 if allow_zero else 1
    if value < minimum:
        raise EconomicsError(f"{field} must be at least {minimum}")
    return value


def _boolean(value: object, field: str) -> bool:
    if not isinstance(value, bool):
        raise EconomicsError(f"{field} must be true or false")
    return value


def load_routing_policy(path: Path) -> RoutingPolicy:
    try:
        payload = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise EconomicsError(f"unable to read routing policy: {exc}") from exc
    if payload.get("version") != 1:
        raise EconomicsError("routing policy version must be 1")
    raw_rules = payload.get("routes")
    if not isinstance(raw_rules, list) or not raw_rules:
        raise EconomicsError("routing policy must define at least one [[routes]] rule")

    rules: list[RouteRule] = []
    seen_ids: set[str] = set()
    for index, raw in enumerate(raw_rules, start=1):
        if not isinstance(raw, dict):
            raise EconomicsError(f"route {index} must be a table")
        rule_id = raw.get("id")
        if not isinstance(rule_id, str) or not rule_id:
            raise EconomicsError(f"route {index} has an invalid id")
        if rule_id in seen_ids:
            raise EconomicsError(f"duplicate route id: {rule_id}")
        seen_ids.add(rule_id)
        model = raw.get("model")
        effort = raw.get("reasoning_effort")
        if not isinstance(model, str) or not model:
            raise EconomicsError(f"route {rule_id} has an invalid model")
        if effort not in {"low", "medium", "high", "xhigh", "max", "ultra"}:
            raise EconomicsError(f"route {rule_id} has an invalid reasoning_effort")
        rules.append(
            RouteRule(
                id=rule_id,
                task_kinds=_string_tuple(raw.get("task_kinds"), f"{rule_id}.task_kinds"),
                complexities=_string_tuple(raw.get("complexities"), f"{rule_id}.complexities"),
                risks=_string_tuple(raw.get("risks"), f"{rule_id}.risks"),
                frequencies=_string_tuple(raw.get("frequencies"), f"{rule_id}.frequencies"),
                latencies=_string_tuple(raw.get("latencies"), f"{rule_id}.latencies"),
                model=model,
                reasoning_effort=effort,
                max_agents=_positive_int(raw.get("max_agents"), f"{rule_id}.max_agents"),
                max_retries=_positive_int(raw.get("max_retries"), f"{rule_id}.max_retries"),
                verification_required=_boolean(
                    raw.get("verification_required", True),
                    f"{rule_id}.verification_required",
                ),
                escalation_triggers=_string_tuple(
                    raw.get("escalation_triggers"), f"{rule_id}.escalation_triggers"
                ),
            )
        )
    return RoutingPolicy(version=1, rules=tuple(rules))


def _matches(allowed: tuple[str, ...], value: str) -> bool:
    return "*" in allowed or value in allowed


def route_task(
    policy: RoutingPolicy,
    *,
    task_kind: str,
    complexity: str,
    risk: str,
    frequency: str,
    latency: str,
) -> RouteDecision:
    if complexity not in LEVELS or risk not in LEVELS:
        raise EconomicsError("complexity and risk must be low, medium, or high")
    if frequency not in FREQUENCIES:
        raise EconomicsError("frequency must be one-off, frequent, or overnight")
    if latency not in LATENCIES:
        raise EconomicsError("latency must be interactive or flexible")
    for rule in policy.rules:
        if all(
            (
                _matches(rule.task_kinds, task_kind),
                _matches(rule.complexities, complexity),
                _matches(rule.risks, risk),
                _matches(rule.frequencies, frequency),
                _matches(rule.latencies, latency),
            )
        ):
            return RouteDecision(
                rule_id=rule.id,
                model=rule.model,
                reasoning_effort=rule.reasoning_effort,
                max_agents=rule.max_agents,
                max_retries=rule.max_retries,
                verification_required=rule.verification_required,
                escalation_triggers=rule.escalation_triggers,
                rationale=(
                    f"first matching policy rule for task={task_kind}, complexity={complexity}, "
                    f"risk={risk}, frequency={frequency}, latency={latency}"
                ),
            )
    raise EconomicsError("no routing rule matched; add an explicit fallback rule")


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def decimal_value(value: str | int | float | Decimal, field: str) -> Decimal:
    try:
        number = Decimal(str(value))
    except InvalidOperation as exc:
        raise EconomicsError(f"{field} must be a decimal number") from exc
    if not number.is_finite() or number < 0:
        raise EconomicsError(f"{field} must not be negative")
    return number


def validate_usage(record: UsageRecord) -> None:
    required = (record.task_id, record.project_id, record.task_kind, record.agent_role, record.model)
    if not all(value.strip() for value in required):
        raise EconomicsError("usage identity fields must not be empty")
    if record.actor_type not in ACTOR_TYPES:
        raise EconomicsError("actor_type must be root or subagent")
    if record.reasoning_effort not in {"none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra"}:
        raise EconomicsError("reasoning_effort is invalid")
    if record.result not in RESULTS:
        raise EconomicsError("result must be verified, partial, failed, or unverified")
    if record.schema_version == 3:
        for field in ("attempt_id", "actor_id", "usage_source"):
            value = getattr(record, field)
            if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", value):
                raise EconomicsError(f"{field} must be an opaque identifier")
        for field in ("parent_actor_id", "retry_of_attempt_id", "evidence_id"):
            value = getattr(record, field)
            if value is not None and (not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", value)):
                raise EconomicsError(f"{field} must be an opaque identifier")
        if record.usage_basis not in {"exclusive_per_actor", "aggregate", "unknown"}:
            raise EconomicsError("invalid usage_basis")
        if record.cost_basis not in {"metered_api_estimate", "subscription_non_marginal", "unknown"}:
            raise EconomicsError("invalid cost_basis")
        if (record.cost_basis == "metered_api_estimate") != (record.estimated_cost_usd is not None):
            raise EconomicsError("only metered API estimates may have a task cost")
        if (record.actor_type == "root") != (record.parent_actor_id is None):
            raise EconomicsError("root must have no parent; subagent must name its parent")
        if record.parent_actor_id == record.actor_id or record.retry_of_attempt_id == record.attempt_id:
            raise EconomicsError("actor or attempt cannot reference itself")
        if record.retries != 0:
            raise EconomicsError("v3 retries must be recorded as separate attempts")
        if record.actor_type == "root" and record.result == "verified" and not record.evidence_id:
            raise EconomicsError("verified root requires an evidence identifier")
    for field in (
        "uncached_input_tokens",
        "cached_input_tokens",
        "cache_write_tokens",
        "output_tokens",
        "reasoning_tokens",
        "tool_calls",
        "retries",
    ):
        value = getattr(record, field)
        if value is not None:
            _positive_int(value, field)
        elif field in {"tool_calls", "retries"}:
            raise EconomicsError(f"{field} is required")
    if (record.reasoning_tokens is not None and record.output_tokens is not None
            and record.reasoning_tokens > record.output_tokens):
        raise EconomicsError("reasoning_tokens cannot exceed output_tokens")
    decimal_value(record.duration_seconds, "duration_seconds")
    if record.estimated_cost_usd is not None:
        decimal_value(record.estimated_cost_usd, "estimated_cost_usd")


def append_usage(path: Path, record: UsageRecord) -> None:
    validate_usage(record)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(record.to_dict(), sort_keys=True) + "\n")


def usage_from_dict(payload: dict[str, Any], line_number: int) -> UsageRecord:
    try:
        version = payload.get("schema_version", 1)
        if version not in (1, 2, 3) or isinstance(version, bool):
            raise EconomicsError("unsupported usage schema version")
        integer_fields = {
            name: (None if payload.get(name) is None else _positive_int(payload[name], name))
            for name in (
                "uncached_input_tokens",
                "cached_input_tokens",
                "cache_write_tokens",
                "output_tokens",
                "reasoning_tokens",
                "tool_calls",
                "retries",
            )
        }
        record = UsageRecord(
            recorded_at=str(payload["recorded_at"]),
            task_id=str(payload["task_id"]),
            goal_id=str(payload["goal_id"]) if payload.get("goal_id") is not None else None,
            project_id=str(payload["project_id"]),
            task_kind=str(payload["task_kind"]),
            agent_role=str(payload["agent_role"]),
            actor_type=str(payload["actor_type"]),
            model=str(payload["model"]),
            reasoning_effort=str(payload["reasoning_effort"]),
            uncached_input_tokens=integer_fields["uncached_input_tokens"] if version >= 2 or integer_fields["uncached_input_tokens"] else None,
            cached_input_tokens=integer_fields["cached_input_tokens"] if version >= 2 or integer_fields["cached_input_tokens"] else None,
            cache_write_tokens=integer_fields["cache_write_tokens"] if version >= 2 or integer_fields["cache_write_tokens"] else None,
            output_tokens=integer_fields["output_tokens"] if version >= 2 or integer_fields["output_tokens"] else None,
            reasoning_tokens=integer_fields["reasoning_tokens"] if version >= 2 or integer_fields["reasoning_tokens"] else None,
            tool_calls=integer_fields["tool_calls"],
            retries=integer_fields["retries"],
            duration_seconds=decimal_value(payload["duration_seconds"], "duration_seconds"),
            result=str(payload["result"]),
            estimated_cost_usd=(
                decimal_value(payload["estimated_cost_usd"], "estimated_cost_usd")
                if payload.get("estimated_cost_usd") is not None
                else None
            ),
            schema_version=version,
            **{field: payload.get(field) for field in ("attempt_id", "actor_id", "parent_actor_id", "retry_of_attempt_id", "usage_basis", "usage_source", "evidence_id", "cost_basis")},
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise EconomicsError(f"invalid usage record on line {line_number}: {exc}") from exc
    validate_usage(record)
    return record


def read_usage(path: Path) -> list[UsageRecord]:
    if not path.is_file():
        raise EconomicsError(f"usage ledger not found: {path}")
    records: list[UsageRecord] = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError as exc:
            raise EconomicsError(f"invalid JSON on line {line_number}: {exc.msg}") from exc
        if not isinstance(payload, dict):
            raise EconomicsError(f"usage record on line {line_number} must be an object")
        records.append(usage_from_dict(payload, line_number))
    return records


def build_economics_report(records: list[UsageRecord]) -> dict[str, Any]:
    v3 = [record for record in records if record.schema_version == 3]
    groups: dict[tuple[str, str | None, str, str], list[UsageRecord]] = {}
    for record in v3:
        validate_usage(record)
        key = (record.project_id, record.goal_id, record.task_id, record.attempt_id)
        groups.setdefault(key, []).append(record)
    for key, actors in groups.items():
        ids = {actor.actor_id for actor in actors}
        if len(ids) != len(actors) or sum(actor.actor_type == "root" for actor in actors) != 1:
            raise EconomicsError("each attempt requires unique actors and exactly one root")
        parents = {actor.actor_id: actor.parent_actor_id for actor in actors}
        for actor in actors:
            seen: set[str] = set()
            current = actor.actor_id
            while current is not None:
                if current in seen or current not in parents:
                    raise EconomicsError("actor parent graph has a cycle or missing parent")
                seen.add(current)
                current = parents[current]
        links = {actor.retry_of_attempt_id for actor in actors}
        if len(links) != 1:
            raise EconomicsError("actors in an attempt must agree on retry linkage")
        previous = next(iter(links))
        seen_attempts = {key[3]}
        while previous is not None:
            if previous in seen_attempts or (*key[:3], previous) not in groups:
                raise EconomicsError("retry graph has a cycle or missing attempt")
            seen_attempts.add(previous)
            previous = groups[(*key[:3], previous)][0].retry_of_attempt_id
    attribution_complete = bool(records) and all(r.schema_version == 3 and r.usage_basis == "exclusive_per_actor" for r in records)
    result_counts = {result: 0 for result in sorted(RESULTS)}
    tasks: dict[tuple[str, str | None, str], str] = {}
    model_counts: dict[str, int] = {}
    agent_counts: dict[str, int] = {}
    totals = {
        "uncached_input_tokens": 0,
        "cached_input_tokens": 0,
        "cache_write_tokens": 0,
        "output_tokens": 0,
        "reasoning_tokens": 0,
        "tool_calls": 0,
        "retries": 0,
    }
    known_cost = Decimal("0")
    known_cost_records = 0
    duration = Decimal("0")
    token_fields = ("uncached_input_tokens", "cached_input_tokens", "cache_write_tokens", "output_tokens")
    incomplete_records = 0
    for record in records:
        key = (record.project_id, record.goal_id, record.task_id)
        tasks.setdefault(key, "unverified")
        if record.actor_type == "root":
            tasks[key] = record.result
        model_counts[record.model] = model_counts.get(record.model, 0) + 1
        agent_counts[record.agent_role] = agent_counts.get(record.agent_role, 0) + 1
        for field in totals:
            value = getattr(record, field)
            if value is not None:
                totals[field] += value
        if any(getattr(record, field) is None for field in token_fields):
            incomplete_records += 1
        duration += record.duration_seconds
        if record.estimated_cost_usd is not None:
            known_cost += record.estimated_cost_usd
            known_cost_records += 1
    for result in tasks.values():
        result_counts[result] += 1
    cache_denominator = (
        totals["uncached_input_tokens"]
        + totals["cached_input_tokens"]
        + totals["cache_write_tokens"]
    )
    verified = result_counts["verified"]
    return {
        "record_count": len(records),
        "attempt_count_v3": len(groups),
        "exclusive_attribution_complete": attribution_complete,
        "task_count": len(tasks),
        "token_complete_records": len(records) - incomplete_records,
        "token_incomplete_records": incomplete_records,
        "legacy_records": sum(record.schema_version == 1 for record in records),
        "result_counts": result_counts,
        "models": dict(sorted(model_counts.items())),
        "agent_roles": dict(sorted(agent_counts.items())),
        "totals": totals,
        "duration_seconds": str(duration),
        "cache_read_ratio": (
            round(totals["cached_input_tokens"] / cache_denominator, 4)
            if cache_denominator and not incomplete_records and attribution_complete
            else None
        ),
        "known_estimated_cost_usd": str(known_cost),
        "cost_known_records": known_cost_records,
        "cost_unknown_records": len(records) - known_cost_records,
        "known_cost_per_verified_outcome_usd": (
            str(known_cost / verified) if verified and known_cost_records == len(records) and attribution_complete else None
        ),
        "tokens_per_verified_outcome": (
            round(
                (
                    totals["uncached_input_tokens"]
                    + totals["cached_input_tokens"]
                    + totals["cache_write_tokens"]
                    + totals["output_tokens"]
                )
                / verified,
                2,
            )
            if verified and not incomplete_records and attribution_complete
            else None
        ),
        "notes": [
            "reasoning_tokens are included within output_tokens and are not double-counted",
            "task outcome comes from the latest root record in ledger order; missing root is unverified",
            "legacy zero token counts are ambiguous and treated as unknown",
            "token totals are observed partial sums unless coverage is complete",
            "unknown costs remain unknown; known-cost efficiency is emitted only with complete coverage",
            "token activity is an operational metric, not an invoice",
            "efficiency is withheld unless every record is v3 with declared exclusive actor usage; claims and evidence are not independently verified",
        ],
    }
