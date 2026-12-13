"""Unprivileged snapshot reader. No brokerage credentials or trade methods."""

import json
import os
from pathlib import Path
import time

from trading_server.bootstrap import prepare
from production.orders import collect, update

prepare(Path.cwd())
from vnpy.rpc import RpcClient


def publish_status(connected, gateways, execution):
    # Keep health independent of the much larger contract list and its validity.
    tmp = Path("status.tmp")
    tmp.write_text(
        json.dumps(
            dict(at=time.time(), rpc=connected, gateways=gateways, execution=execution)
        )
    )
    tmp.replace("status.json")


gate = os.environ["GATE"]
address = "tcp://" + os.environ["RPC_HOST"]
rpc = RpcClient()
rpc.subscribe_topic("heartbeat")
rpc.start(address + ":4101", address + ":4102")
try:
    rows = {}
    try:
        server = rpc.get_server_status(timeout=7000)
    except Exception:
        try:
            names = json.loads(Path("status.json").read_bytes())["gateways"]
        except (OSError, ValueError, KeyError):
            names = []
        publish_status(False, dict.fromkeys(names, "UNKNOWN"), None)
        raise
    states = {name: row["state"] for name, row in server["gateways"].items()}
    switches = set()
    tracked = collect()
    for name, observed in server["gateways"].items():
        if not observed["enabled"]:
            continue
        row = dict(
            gateway=name,
            kind=observed["kind"],
            state="UNAVAILABLE",
            symbols=[],
            accounts=[],
            order_types=[],
            trading=False,
            execution_enabled=False,
            account=None,
        )
        rows[name] = row
        try:
            observed_at = time.time()
            snap = rpc.get_gateway_snapshot(name, timeout=10000)
        except Exception:  # A disconnected gateway must not hide other gateways.
            continue
        try:
            update(tracked, name, snap, observed_at)
        except (OSError, KeyError, TypeError, ValueError, AttributeError) as exc:
            print("委托快照暂不可用", name, type(exc).__name__)
        status = snap["status"]
        states[name] = status["state"]
        policy = status.get("strategy", {})
        if type(policy.get("execution_enabled")) is bool:
            switches.add(policy["execution_enabled"])
        row.update(
            state=status["state"],
            symbols=sorted(
                {c.vt_symbol for c in snap["contracts"] if c.gateway_name == name}
            ),
            accounts=sorted(
                {a.accountid for a in snap["accounts"] if a.gateway_name == name}
            ),
            execution_enabled=policy.get("execution_enabled") is True,
            order_types=policy.get("types", []),
            time_in_force=policy.get("time_in_force"),
            post_only=policy.get("post_only"),
            reduce_only=policy.get("reduce_only"),
        )
        if (
            policy
            and status.get("authenticated")
            and status.get("account_initialized")
            and status.get("trading_account")
            and status["state"] == "READY"
        ):
            row["account"] = status["trading_account"]
            if (
                row["execution_enabled"]
                and not server["readonly"]
                and status.get("trading_ready", True)
                and status.get("trading_enabled", True)
            ):
                row["trading"] = True
    publish_status(
        server["rpc_active"], states, switches.pop() if len(switches) == 1 else None
    )
    data = dict(rows[gate], gateways=rows, at=time.time())
    Path("catalog.tmp").write_text(json.dumps(data))
    Path("catalog.tmp").replace("catalog.json")
finally:
    rpc.stop()
    rpc.join()
