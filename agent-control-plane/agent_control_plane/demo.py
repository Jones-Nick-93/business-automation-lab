from __future__ import annotations

import json
import tempfile
from pathlib import Path

from .models import TaskPacket
from .policy import AuthorityPolicy
from .store import TaskStore
from .supervisor import Supervisor


def run_demo() -> dict[str, object]:
    root = Path(__file__).resolve().parents[1]
    packet_data = json.loads((root / "fixtures" / "synthetic-task.json").read_text(encoding="utf-8"))
    policy = AuthorityPolicy.from_toml(root / "policies" / "authority.toml")
    with tempfile.TemporaryDirectory(prefix="agent-control-plane-demo-") as temp_dir:
        with TaskStore(Path(temp_dir) / "demo.sqlite3", policy) as store:
            store.initialize()
            packet = TaskPacket.from_dict(packet_data)
            store.submit(packet)
            initial_directives = Supervisor(store).tick()["directives"]
            leased = store.lease("worker", "synthetic-worker")
            assert leased is not None
            store.heartbeat(packet.task_id, "synthetic-worker")
            store.submit_result(packet.task_id, "synthetic-worker", {"facts": [], "source": "synthetic://order-1"})
            store.record_validation(packet.task_id, "synthetic-validator", True, ["schema", "timestamps"])
            store.record_challenge(packet.task_id, "synthetic-challenger", True, ["no material contradiction"])
            return {
                "task": store.get(packet.task_id),
                "initial_directives": initial_directives,
                "events": store.events(packet.task_id),
                "receipt": store.receipt(packet.task_id),
                "provider_dispatch_enabled": policy.provider_dispatch_enabled,
            }


def main() -> int:
    print(json.dumps(run_demo(), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
