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
    snap = rpc.get_gateway_snapshot(gate, timeout=10000)
    symbols = sorted({c.vt_symbol for c in snap["contracts"] if c.gateway_name == gate})
    accounts = sorted({a.accountid for a in snap["accounts"] if a.gateway_name == gate})
    data = dict(
        gateway=gate,
        symbols=symbols,
        accounts=accounts,
        state=snap["status"]["state"],
        at=time.time(),
        order_types=[],
        trading=False,
        permissions=["market.read", "account.read"],
    )
    status = snap["status"]
    sides = {
        "qmt": ["LONG:OPEN", "SHORT:CLOSE"],
        "binance_spot": ["LONG:NONE", "SHORT:NONE"],
    }
    kind = status.get("kind")
    if (
        kind in sides
        and status.get("authenticated")
        and status.get("account_initialized")
        and status.get("trading_account")
    ):
        data["declaration"] = dict(
            kind=kind,
            account=status["trading_account"],
            types=["LIMIT"],
            sides=sides[kind],
        )
    Path("catalog.tmp").write_text(json.dumps(data))
    Path("catalog.tmp").replace("catalog.json")
finally:
    rpc.stop()
    rpc.join()
