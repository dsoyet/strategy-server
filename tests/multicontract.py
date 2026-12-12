"""Isolated official ScriptTrader + RoutedRpcGateway + two native market leases."""

import json
import os
from pathlib import Path
import socket
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from types import SimpleNamespace
from datetime import datetime, UTC

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [
    str(ROOT),
    str(ROOT / ".venv/script"),
    str(ROOT.parent / "trading-server/src"),
]
from production.markets import Markets, StopEvent
from trading_server.bootstrap import prepare


def wait(predicate, timeout=10):
    end = monotonic() + timeout
    while monotonic() < end:
        if predicate():
            return
        sleep(0.05)
    raise AssertionError("timed out")


def experiment(folder):
    prepare(folder)
    from trading_server.config import load
    from trading_server.service import Runtime
    from trading_server.client import add_remote
    from vnpy.trader.engine import MainEngine
    from vnpy.trader.object import ContractData, TickData
    from vnpy.trader.constant import Exchange, Product
    from vnpy_scripttrader import ScriptTraderApp

    with socket.socket() as rep, socket.socket() as pub:
        for sock in (rep, pub):
            sock.bind(("127.0.0.1", 0))
        ports = dict(
            rep="tcp://127.0.0.1:" + str(rep.getsockname()[1]),
            pub="tcp://127.0.0.1:" + str(pub.getsockname()[1]),
        )
    (folder / "mock.json").write_text(json.dumps(dict(symbol="ONE", empty=True)))
    path = folder / "config.json"
    path.write_text(
        json.dumps(
            dict(
                runtime="service",
                rpc=ports,
                allow_trading=False,
                allow_connections=True,
                market_data=dict(idle_seconds=2),
                gateways=[
                    dict(
                        name="TEST",
                        kind="mock",
                        enabled=True,
                        auto_connect=True,
                        setting_file="mock.json",
                    )
                ],
            )
        )
    )
    server = Runtime(load(path))
    main = None
    stop = StopEvent()
    book = None
    try:
        gate = server.main.gateways["TEST"]
        gate.unsubscribe = lambda req: None
        gate.on_contract(
            ContractData(
                gateway_name="TEST",
                symbol="TWO",
                name="second",
                exchange=Exchange.LOCAL,
                product=Product.FUTURES,
                size=1,
                pricetick=1,
            )
        )
        a, b = "ONE.LOCAL", "TWO.LOCAL"
        wait(lambda: server.main.get_contract(a) and server.main.get_contract(b))
        prepare(folder / "client")
        main = MainEngine()
        gateway = add_remote(main, "TEST")
        gateway.connect({"主动请求地址": ports["rep"], "推送订阅地址": ports["pub"]})
        engine = main.add_app(ScriptTraderApp)
        view = {}
        book = Markets(
            dict(gateway="TEST", symbols=[a, b], stale_seconds={a: 1, b: 4}),
            gateway,
            engine,
            stop,
            print,
            view.update,
            "unused",
        )
        book.online = True
        values = {}
        engine.observer = SimpleNamespace(
            quotes=book.quotes, wait_quote=book.wait_quote, ui=values.update
        )
        script = folder / "program.py"
        script.write_text(
            "def run(engine):\n"
            "    first = engine.wait_quote(timeout=5)\n"
            "    engine.ui(**{first.vt_symbol: first.last_price})\n"
            "    for tick in engine.quotes():\n"
            "        engine.ui(**{tick.vt_symbol: tick.last_price})\n"
        )
        sys.path.insert(0, str(folder))
        engine.start_strategy(str(ROOT / "production/bridge.py"))
        wait(lambda: len(values) == 2)
        first = dict(book.leases)

        def emit(symbol, price):
            gate.on_tick(
                TickData(
                    gateway_name="TEST",
                    symbol=symbol,
                    exchange=Exchange.LOCAL,
                    datetime=datetime.now(UTC),
                    last_price=price,
                )
            )

        emit("TWO", 107)
        wait(
            lambda: (
                values.get(b) == 107
                and book.states.get(a) == "stale"
                and book.renewed == {a, b}
            )
        )
        assert book.get_tick(a) is None and book.get_tick(b).last_price == 107
        assert all(book.leases[s] != first[s] for s in (a, b))
        assert len(server.market_leases.leases) == 2
        try:
            book.get_tick("NO.LOCAL")
            raise AssertionError("out of scope")
        except PermissionError:
            pass
        emit("ONE", 109)
        wait(lambda: values.get(a) == 109 and view.get("fault") is None)
        assert book.get_tick(b).last_price == 107
        client = gateway.client
        client.on_disconnected()
        wait(lambda: not book.online and book.states.get(a) == "offline")
        assert book.get_tick(a) is None and book.get_tick(b) is None
        wait(
            lambda: (
                book.online and gateway.client is not client and len(book.leases) == 2
            )
        )
        emit("ONE", 112)
        emit("TWO", 113)
        wait(
            lambda: values.get(a) == 112 and values.get(b) == 113 and not view["fault"]
        )
        stop.set()
        engine.stop_strategy()
        book.close()
        assert not server.market_leases.leases and not server.market_leases.upstream
        assert not gate.requests and not gate.cancels
        print(
            "ScriptTrader: independent cache, expiry, recovery, renewal, release passed"
        )
    finally:
        stop.set()
        if book:
            engine.stop_strategy()
            book.close()
        if main:
            main.close()
        server.close()
        from vnpy.trader.logger import logger

        logger.remove()


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        try:
            experiment(Path(tmp))
        finally:
            os.chdir(ROOT)
