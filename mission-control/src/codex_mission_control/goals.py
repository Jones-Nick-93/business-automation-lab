"""Deterministic Goal packet creation and native Goal prompt rendering."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path


SLUG_PATTERN = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


class GoalError(ValueError):
    """Raised when a Goal packet cannot be created or read safely."""


@dataclass(frozen=True)
class GoalSpec:
    slug: str
    title: str
    outcome: str
    verification: str
    constraints: tuple[str, ...] = ()
    boundaries: tuple[str, ...] = ()
    iteration_policy: str = "Continue while a safe, bounded next action remains."
    blocked_condition: str = (
        "Stop before approval gates, user decisions, external writes, or material scope expansion."
    )


def _bullets(values: tuple[str, ...], fallback: str) -> str:
    selected = values or (fallback,)
    return "\n".join(f"- {value}" for value in selected)


def _goal_markdown(spec: GoalSpec) -> str:
    return f"""# Goal: {spec.title}

## Outcome

{spec.outcome}

## Verification surface

{spec.verification}

## Constraints

{_bullets(spec.constraints, "Preserve existing work and avoid unapproved external actions.")}

## Boundaries

{_bullets(spec.boundaries, "Work only in the explicitly assigned repository and paths.")}

## Iteration policy

{spec.iteration_policy}

## Blocked stop condition

{spec.blocked_condition}

## Completion evidence

- Final diff or generated artifacts reviewed.
- Relevant tests or checks recorded with exact commands and results.
- Residual risks and the best next action documented.
"""


PACKET_FILES = {
    "WORKGRAPH.md": """# Work graph

## Wave 0: orientation

- Resolve the canonical repository, branch or worktree, repository class, and applicable instructions.
- Confirm the Goal contract and approval boundaries.

## Wave 1: discovery

- Assign independent read-only investigation where parallel evidence will reduce uncertainty.
- Record facts, assumptions, dependencies, and conflicts.

## Wave 2: implementation

- Use one owner per disjoint file scope.
- Avoid overlapping writes to one checkout; use worktrees when parallel implementation is justified.

## Wave 3: verification

- Run targeted checks first, then the canonical repository check.
- Review evidence independently from implementation claims.

## Wave 4: closeout

- Reconcile decisions, evidence, residual risks, and career or portfolio proof where appropriate.
""",
    "ASSIGNMENTS.md": """# Agent assignments

For every assignment, fill in every field before dispatch.

## Assignment template

- Agent role:
- Canonical absolute repository path:
- Branch or worktree:
- Repository class: private | public | sanitizing
- Access: read-only | bounded write
- Owned paths:
- Forbidden paths and actions:
- Expected output:
- Acceptance criteria:
- Verification command or evidence:
- Approval gates:
""",
    "EVIDENCE.md": """# Evidence ledger

| Claim | Evidence | Status | Owner |
|---|---|---|---|
| Goal outcome is satisfied | Pending | UNVERIFIED | Main agent |

Use VERIFIED, PARTIAL, FAILED, or UNVERIFIED. Never upgrade a claim without evidence.
""",
    "DECISIONS.md": """# Decision log

| Decision | Options considered | Reason | Consequence |
|---|---|---|---|
| Pending | Pending | Pending | Pending |
""",
    "FINAL-GATE.md": """# Final gate

- [ ] Goal outcome is met.
- [ ] Acceptance criteria are verified.
- [ ] Final diff or artifacts were reviewed.
- [ ] Secrets, private data, and accidental files were checked.
- [ ] Claims match reproducible evidence.
- [ ] Residual risks are documented.
- [ ] Approval-gated external actions remain unperformed unless explicitly authorized.
""",
}


def create_goal_packet(output_root: Path, spec: GoalSpec) -> Path:
    if not SLUG_PATTERN.fullmatch(spec.slug):
        raise GoalError("slug must use lowercase letters, numbers, and single hyphens")
    if not all((spec.title.strip(), spec.outcome.strip(), spec.verification.strip())):
        raise GoalError("title, outcome, and verification must not be empty")

    goal_directory = output_root.resolve() / spec.slug
    if goal_directory.exists():
        raise GoalError(f"goal directory already exists: {goal_directory}")

    goal_directory.mkdir(parents=True)
    (goal_directory / "GOAL.md").write_text(_goal_markdown(spec), encoding="utf-8")
    for name, contents in PACKET_FILES.items():
        (goal_directory / name).write_text(contents, encoding="utf-8")
    return goal_directory


def _read_section(markdown: str, heading: str) -> str:
    match = re.search(
        rf"^## {re.escape(heading)}\s*$\n+(.*?)(?=^## |\Z)",
        markdown,
        flags=re.MULTILINE | re.DOTALL,
    )
    if not match:
        raise GoalError(f"missing Goal section: {heading}")
    value = match.group(1).strip()
    if not value:
        raise GoalError(f"empty Goal section: {heading}")
    return value


def render_native_goal(goal_file: Path) -> str:
    if not goal_file.is_file():
        raise GoalError(f"Goal file not found: {goal_file}")
    markdown = goal_file.read_text(encoding="utf-8")
    outcome = _read_section(markdown, "Outcome")
    verification = _read_section(markdown, "Verification surface")
    constraints = _read_section(markdown, "Constraints").replace("\n", " ")
    boundaries = _read_section(markdown, "Boundaries").replace("\n", " ")
    iteration = _read_section(markdown, "Iteration policy")
    blocked = _read_section(markdown, "Blocked stop condition")
    return (
        f"/goal {outcome} Verify completion with: {verification} "
        f"Constraints: {constraints} Boundaries: {boundaries} "
        f"Between iterations: {iteration} If blocked: {blocked}"
    )
