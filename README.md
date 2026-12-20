# Business Automation Lab

Five independent, runnable examples for reliable business data and AI workflows.
Built for buyers who need maintainable software, measurable acceptance criteria
and a clear handoff. Each example uses fabricated inputs and local execution.

| Demo | Buyer problem | Proof |
| --- | --- | --- |
| [Governed Agent Workflow](agent-control-plane/) | Coordinate tasks and reviews with bounded authority | SQLite task ledger, leases, validation and challenge receipts |
| [Agent Mission Control](mission-control/) | Scope work, choose a route and measure usage | Goal packets, synthetic routing and attribution checks |
| [SQL schema discovery and relational import](sqlserver-schema-discovery/) | Understand schemas and cleanly import related records | T-SQL read-only templates; standalone SQLite import with 10 checks |
| [Resilient API Client](resilient-api-client/) | Recover from transient requests and conflicts | Simulated token refresh, retries and error handling |
| [Master Append](master-append/) | Build repeatable reporting workbooks | Deduplication, snapshot replacement and atomic Excel writes |

## Run all examples

Python 3.11+ is required. Install demo dependencies:

```sh
python -m pip install -r requirements.txt
python check.py
```

The runner executes each component's tests and synthetic demo in an isolated
working directory, and verifies the SQLite acceptance receipt. Nothing
requires an API key or production connection. The SQL Server template is
statically validated; the relational SQLite example is a separate executable
demo. Results describe synthetic fixtures, not paid client outcomes.

The three prepackaged libraries retain their own MIT licenses. The remaining
public demonstration extracts are supplied as portfolio examples; no additional
license is granted here.

## Verified local results

| Demo | Tests passed | Recorded demonstration |
| --- | ---: | --- |
| Governed Agent Workflow | 17 | One fabricated task reached completion with a review receipt |
| Agent Mission Control | 30 | Fictional routing decision and usage report, unknown cost preserved |
| Database toolkit | 5 | Separate SQLite demo passed ten acceptance checks and loaded 1,200 records with zero reinsertions |
| Resilient API Client | 15 | Three simulated requests including recovery from a 503 and explicit conflict handling |
| Master Append | 14 | Four synthetic rows, two retained snapshots and unchanged replay |
| **Total** | **81** | **Five runnable demos and ten additional relational checks** |

Locally verified using Python 3.12 and the pinned requirements. GitHub Actions runs the same check command. The illustrated evidence is based on synthetic fixtures and describes the tested scope.

[AI orchestration](assets/agent-control-plane.png) · [Mission planning](assets/mission-control.png) · [Database/ETL](assets/sqlserver-schema-discovery.png) · [API integration](assets/resilient-api-client.png) · [Excel reporting](assets/master-append.png)
