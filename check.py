import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent

def run(directory, *args, pythonpath=None):
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if pythonpath:
        env["PYTHONPATH"] = str(ROOT / directory / pythonpath)
    subprocess.run([sys.executable, *args], cwd=ROOT / directory, env=env, check=True)

def main():
    for name in ("master-append", "resilient-api-client"):
        run(name, "-m", "pytest", "-q", "-p", "no:cacheprovider")
        run(name, "examples/run_demo.py")
    run("agent-control-plane", "-m", "unittest", "discover", "-s", "tests", "-v")
    run("agent-control-plane", "-m", "agent_control_plane.demo")
    run("mission-control", "-m", "unittest", "discover", "-s", "tests", "-v", pythonpath="src")
    run("mission-control", "demo.py")
    run("sqlserver-schema-discovery", "-m", "unittest", "discover", "-s", "tests", "-v")
    with tempfile.TemporaryDirectory() as temporary:
        out = Path(temporary) / "relational"
        run("sqlserver-schema-discovery", "relational_demo.py", "--output", str(out))
        result = json.loads((out / "receipt.json").read_text())
        assert result["passed"] and len(result["checks"]) == 10
    print("All five demonstrations and checks passed.")

if __name__ == "__main__":
    main()
