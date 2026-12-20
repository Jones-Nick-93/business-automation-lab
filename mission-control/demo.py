import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent

def invoke(*args):
    result = subprocess.run([sys.executable, str(ROOT / "codexctl.py"), *args],
                            cwd=ROOT, check=True, capture_output=True, text=True)
    return result.stdout

with tempfile.TemporaryDirectory() as directory:
    out = Path(directory)
    ledger = out / "synthetic-usage.jsonl"
    route = json.loads(invoke("route-task", "--task-kind", "small-edit", "--risk",
                              "low", "--complexity", "low", "--json"))
    invoke("new-goal", "--slug", "order-health", "--title", "Order pipeline health",
           "--outcome", "Detect failed order imports", "--verification",
           "Synthetic checks pass", "--output-root", str(out))
    goal = invoke("goal-command", "--goal", str(out / "order-health" / "GOAL.md"))
    invoke("record-usage", "--ledger", str(ledger), "--task-id", "demo-task",
           "--project-id", "fixture", "--task-kind", "small-edit", "--agent-role",
           "worker", "--actor-type", "root", "--model", "demo-efficient-model",
           "--reasoning-effort", "low", "--output-tokens", "100", "--result", "verified")
    report = json.loads(invoke("economics-report", "--ledger", str(ledger), "--json"))
    assert route["model"] == "demo-efficient-model"
    assert report["task_count"] == 1
    assert report["known_cost_per_verified_outcome_usd"] is None
    print(json.dumps({"route": route, "goal": goal.strip(), "usage": report}, indent=2))
