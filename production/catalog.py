"""Unprivileged snapshot reader. No brokerage credentials or trade methods."""

import json
import os
from pathlib import Path
import time

from trading_server.bootstrap import prepare

prepare(Path.cwd())
from vnpy.rpc import RpcClient

gate = os.environ["GATE"]
address = "tcp://" + os.environ["RPC_HOST"]
rpc = RpcClient()
rpc.subscribe_topic("heartbeat")
rpc.start(address + ":4101", address + ":4102")
try:
    rows = {}
    server = rpc.get_server_status(timeout=7000)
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
            permissions=["market.read", "account.read"],
        )
        rows[name] = row
        try:
            snap = rpc.get_gateway_snapshot(name, timeout=10000)
        except Exception:  # A disconnected gateway must not hide other gateways.
            continue
        status = snap["status"]
        policy = status.get("strategy", {})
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
        )
        if (
            policy
            and status.get("authenticated")
            and status.get("account_initialized")
            and status.get("trading_account")
            and status["state"] == "READY"
        ):
            row["declaration"] = dict(
                kind=status["kind"],
                account=status["trading_account"],
                types=policy["types"],
                sides=policy["sides"],
            )
            row["permissions"] += ["position.read", "order.read", "trade.read"]
            if (
                row["execution_enabled"]
                and not server["readonly"]
                and status.get("trading_ready", True)
                and status.get("trading_enabled", True)
            ):
                row["trading"] = True
                row["permissions"] += ["submit", "cancel"]
    data = dict(rows[gate], gateways=rows, at=time.time())
    Path("catalog.tmp").write_text(json.dumps(data))
    Path("catalog.tmp").replace("catalog.json")
finally:
    rpc.stop()
    rpc.join()
