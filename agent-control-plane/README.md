# Governed Agent Workflow

A public deterministic slice of a privately developed task control plane for
business automation. Work packets define scope, risk, budget and acceptance.
SQLite persists task state, dependencies, expiring leases, review outcomes and
receipts. Workers cannot self-approve failed reviews or submit under another
worker's lease. The supervisor emits review directives without calling models.

```mermaid
flowchart LR
    A[Scoped task] --> B[Policy and dependencies]
    B --> C[Worker lease]
    C --> D[Validation]
    D --> E[Independent challenge]
    E --> F[Receipt]
    D -->|Fail| G[Resolver]
```

Run from this directory with Python 3.11+:

```sh
python -m unittest discover -s tests -v
python -m agent_control_plane.demo
```

The demo executes a fabricated service-order task from submission to receipt,
including worker, validator and challenger state transitions. Tests exercise
duplicate submissions, lease expiry, spend caps, dependencies and approval gates.
The package omits private provider adapters, real routes, credentials, ledgers,
deployment configuration and domain-specific workflows. No model calls, payments,
network actions or actual customer records are involved.
