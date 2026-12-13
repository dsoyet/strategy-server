"""Native OMS fixtures only. No broker, RPC listener or strategy process."""

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from vnpy.trader.constant import Direction, Exchange, Offset, OrderType, Status
from vnpy.trader.object import OrderData, TradeData, OrderRequest
from production import orders

now = datetime.now(timezone.utc)
ts = now.timestamp()
req = OrderRequest(
    "ONE", Exchange.LOCAL, Direction.LONG, OrderType.LIMIT, 2, 10, Offset.OPEN
)
row = orders.receipt("r1", "account", "TEST.123", req, ts)
order = OrderData(
    "TEST", "ONE", Exchange.LOCAL, "123", direction=Direction.LONG, datetime=now
)
order.extra = {"exchange_order_id": "555"}


def trade(tid, oid="123", symbol="ONE", gateway="TEST"):
    return TradeData(
        gateway,
        symbol,
        Exchange.LOCAL,
        oid,
        tid,
        direction=Direction.LONG,
        price=9.5,
        volume=1,
        datetime=now,
    )


first = trade("a")
second = trade("b", "ONE:exchange:555")
second.extra = {"order_reference": "exchange_order_id", "exchange_order_id": "555"}
unrelated = [trade("c", "456"), trade("d", symbol="TWO"), trade("e", gateway="OTHER")]
orders.reconcile([row], "TEST", "account", [order], unrelated, ts)
assert row["status"] == "未确认" and not row["fills"]
order.status = Status.NOTTRADED
order.extra["uncertain"] = True
orders.reconcile([row], "TEST", "account", [order], [], ts)
assert row["status"] == "未确认"
order.extra["uncertain"] = False
orders.reconcile([row], "TEST", "account", [order], [], ts)
assert row["status"] == "未成交"

with (
    TemporaryDirectory() as tmp,
    patch.object(os, "O_NOFOLLOW", 0, create=True),
    patch.object(os, "O_NONBLOCK", 0, create=True),
):
    orders.VIEWS = Path(tmp) / "views"
    orders.CACHE = Path(tmp) / "history"
    path = orders.VIEWS / "one" / "view.json"
    path.parent.mkdir(parents=True)
    orders.CACHE.mkdir()
    source = json.dumps(dict(receipts=[row], installation="v1", result="正常结束"))
    path.write_text(source)

    def show():
        data = json.loads(path.read_text())
        orders.project(data, "one", "v1")
        assert data["result"] == "正常结束" and "receipts" not in data
        return data

    def sync(state, trades, delta, account="account"):
        order.status = state
        snap = dict(status=dict(trading_account=account), orders=[order], trades=trades)
        orders.update(orders.collect(), "TEST", snap, ts + delta)

    sync(Status.PARTTRADED, [first], 1, "other")
    assert show()["orders"] == [["TEST.123", "ONE.LOCAL", "买开", "2", "10", "未成交"]]
    assert not show().get("fills")
    sync(Status.PARTTRADED, [first, first, *unrelated], 2)
    assert show()["orders"][0][-1] == "部分成交" and len(show()["fills"]) == 1
    sync(Status.ALLTRADED, [second], 3)
    sync(Status.SUBMITTING, [], 4)
    assert show()["orders"][0][-1] == "全部成交" and len(show()["fills"]) == 2
    assert all(f[1:] == ["TEST.123", "1", "9.5"] for f in show()["fills"])
    for slot, installation in [("other", "v1"), ("one", "v2")]:
        data = json.loads(source)
        orders.project(data, slot, installation)
        assert not data.get("fills")
    assert path.read_text() == source
print("Order attribution, late partial/final fills, deduplication and isolation passed")
