"""Execute every documented example against ScriptTrader, with no network transport."""

from pathlib import Path
import re
import sys
from types import SimpleNamespace
from unittest.mock import Mock, patch

root = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root), str(root / ".venv/script")]
from vnpy.trader.constant import Direction, Exchange, Offset, OrderType, Product
from vnpy.trader.object import ContractData, OrderData
from vnpy_scripttrader.engine import ScriptEngine
from production.admin import parse
from production.channel import attach

gateway = SimpleNamespace(
    gateway_name="TEST",
    remote_status=dict(state="READY", kind="binance_portfolio"),
    _check_ready=Mock(),
)
symbols = ["ONE.LOCAL", "TWO.LOCAL"]
contracts = {
    s: ContractData("TEST", s.split(".")[0], Exchange.LOCAL, s, Product.FUTURES, 1, 1)
    for s in symbols
}
main = Mock()
main.get_contract.side_effect = contracts.get
main.send_order.side_effect = lambda req, name: gateway.send_order(req)
main.cancel_order.side_effect = lambda req, name: gateway.cancel_order(req)
main.get_order.return_value = OrderData("TEST", "ONE", Exchange.LOCAL, "123")
engine = ScriptEngine(main, Mock())
record = Mock()
attach(engine, gateway, record)
tick = SimpleNamespace(vt_symbol=symbols[0], last_price=9)
engine.quotes = lambda: iter([tick])
engine.wait_quote = lambda timeout: tick
engine.market_state = lambda: dict.fromkeys(symbols, "live")
engine.stopping = Mock()
engine.stopping.is_set.side_effect = [False, True]
engine.ui = Mock()
engine.event = Mock()
engine.save_state = Mock()
engine.load_state = lambda: None
examples = re.findall(
    r"```python\n(.*?)```", (root / "STRATEGY_API.md").read_text(encoding="utf8"), re.S
)
assert len(examples) == 3
with patch(
    "production.channel.request", return_value=dict(vt_orderid="TEST.123")
) as wire:
    for source in examples:
        info = parse(source, dict(gateway="TEST", symbols=symbols))
        assert (
            info.get("kind", "长期")
            == {"一次挂单": "一次性", "行情观察": "组合", "条件买入": "长期"}[
                info["name"]
            ]
        )
        ns = {}
        exec(source, ns)
        ns["run"](engine)
    assert wire.call_count == 2 and engine.ui.call_count == 2
    assert record.call_count == 2 and record.call_args.args[0] == "TEST.123"
    assert record.call_args.args[1].vt_symbol == "ONE.LOCAL"
    engine.save_state.assert_called_with({"vt_orderid": "TEST.123"})
    engine.load_state = lambda: {"trigger": 9}
    ns["run"](engine)
    assert wire.call_count == 2
    for method, side, offset in [
        (engine.buy, "LONG", "OPEN"),
        (engine.sell, "SHORT", "CLOSE"),
        (engine.short, "SHORT", "OPEN"),
        (engine.cover, "LONG", "CLOSE"),
    ]:
        assert method(symbols[1], 10, 1) == "TEST.123"
        action, name, order = wire.call_args.args
        assert (
            action,
            name,
            order["vt_symbol"],
            order["direction"],
            order["offset"],
        ) == ("send_order", "TEST", symbols[1], side, offset)
    engine.send_order(symbols[0], 10, 1, Direction.LONG, Offset.OPEN, post_only=True)
    assert wire.call_args.args[2]["time_in_force"] == "GTX"
    engine.send_order(
        symbols[0],
        0,
        1,
        Direction.SHORT,
        Offset.NONE,
        OrderType.MARKET,
        reduce_only=True,
    )
    assert (
        wire.call_args.args[2]["price"] is None
        and wire.call_args.args[2]["offset"] == "CLOSE"
    )
    count = record.call_count
    engine.cancel_order("TEST.123")
    assert record.call_count == count
    wire.assert_called_with("cancel_order", "TEST", {"vt_orderid": "TEST.123"})
    # Recording failures must not change a successful return or cause a resend.
    with patch("production.channel.logging.exception") as logged:
        record.side_effect = OSError("disk full")
        sent = wire.call_count
        assert engine.buy(symbols[0], 10, 1) == "TEST.123"
        assert wire.call_count == sent + 1 and logged.called
        record.side_effect = None
    failure = RuntimeError("UNKNOWN")
    failure.vt_orderid = "TEST.456"
    wire.side_effect = failure
    try:
        engine.buy(symbols[0], 10, 1)
        raise AssertionError("unknown outcome was swallowed")
    except RuntimeError as exc:
        assert exc is failure and record.call_args.args[0] == "TEST.456"
    wire.side_effect = None
    gateway.client = Mock()
    gateway.client.get_all_active_orders.return_value = [
        SimpleNamespace(gateway_name="OTHER")
    ]
    for kind in ("qmt", "ib"):
        gateway.remote_status["kind"] = kind
        assert engine.get_all_active_orders() == []
    gateway.remote_status["state"] = "DISCONNECTED"
    try:
        engine.buy(symbols[0], 10, 1)
        raise AssertionError("offline")
    except ConnectionError:
        pass
print("Documented scripts and native routing passed")
