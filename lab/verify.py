"""Local-only integration against the sibling Trading Server's actual Runtime."""

import json
import multiprocessing as mp
import os
import socket
import sys
import tempfile
import threading
from copy import copy
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from queue import Queue
from time import monotonic, sleep

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / ".venv/script"), str(ROOT.parent / "trading-server/src")]
from snapshot import Snapshot, after_exit, load
from trading_server.bootstrap import prepare

NAMES = ("SIM_A", "SIM_B")
SYMBOL = "SIM_A_SYMBOL.LOCAL"
MODES = ("natural", "failure", "stop", "crash")


def wait(predicate, description, timeout=10):
    deadline = monotonic() + timeout
    while not predicate():
        if monotonic() > deadline:
            raise TimeoutError(description)
        sleep(0.025)


def configuration(root):
    from trading_server.config import load as config

    with socket.socket() as req, socket.socket() as pub:
        for sock in (req, pub):
            sock.bind(("127.0.0.1", 0))
        addresses = [f"tcp://127.0.0.1:{s.getsockname()[1]}" for s in (req, pub)]
    (root / "mock.json").write_text("{}")
    cfg = {
        "allow_trading": False,
        "allow_connections": True,
        "runtime": "server",
        "rpc": dict(zip(("rep", "pub"), addresses)),
        "market_data": {"idle_seconds": 10},
        "gateways": [
            {
                "name": n,
                "kind": "mock",
                "enabled": True,
                "auto_connect": True,
                "setting_file": "mock.json",
            }
            for n in NAMES
        ],
    }
    path = root / "server.json"
    path.write_text(json.dumps(cfg))
    return config(path)


def seed(runtime):
    from trading_server.mock import MockGateway
    from vnpy.trader.constant import Direction, Exchange, Status
    from vnpy.trader.object import OrderData, TradeData

    for name, gate in runtime.main.gateways.items():
        assert isinstance(gate, MockGateway)
        fields = {
            "gateway_name": name,
            "symbol": name + "_SYMBOL",
            "exchange": Exchange.LOCAL,
            "orderid": "same.id",
            "direction": Direction.LONG,
            "volume": 2,
            "price": 100,
        }
        # Inject callback fixtures only. No order requests.
        gate.on_order(OrderData(**fields, traded=1, status=Status.PARTTRADED))
        gate.on_trade(TradeData(**(fields | {"volume": 1}), tradeid="fill.1"))
    wait(lambda: len(runtime.main.get_all_trades()) == 2, "callback seed")


def baseline(setting, runtime):
    from vnpy.rpc.client import RemoteException
    from vnpy.trader.constant import Exchange
    from vnpy.trader.engine import MainEngine
    from vnpy.trader.object import SubscribeRequest
    from vnpy_rpcservice.rpc_gateway import RpcGateway

    main = MainEngine()
    g = main.add_gateway(RpcGateway)
    try:
        g.connect(setting)
        wait(
            lambda: len(main.get_all_positions()) == 2 and main.get_all_trades(),
            "raw init",
        )
        assert len(main.get_all_contracts()) == 2
        assert len(main.get_all_accounts()) == 1
        assert [o.vt_orderid for o in main.get_all_orders()] == ["RPC.same.id"]
        assert [t.vt_tradeid for t in main.get_all_trades()] == ["RPC.fill.1"]
        try:
            g.client.acquire_market_data("SIM_B", "SIM_B_SYMBOL.LOCAL", timeout=3000)
        except RemoteException as exc:
            assert "MARKET_SUBSCRIPTION_NOT_RELEASABLE" in str(exc)
        else:
            raise AssertionError("unsupported lease accepted")
        req = SubscribeRequest("SIM_B_SYMBOL", Exchange.LOCAL)
        g.subscribe(req)
        g.subscribe(req)
        wait(lambda: main.get_tick(req.vt_symbol), "official tick")
        assert main.get_tick(req.vt_symbol).last_price == 100
        assert len(runtime.main.gateways["SIM_B"].subscriptions) == 1
        assert g.client.get_market_data_state("SIM_B", req.vt_symbol)["state"] == "live"
        # Advance the age of the mock receipt, not the machine clock.
        key = ("SIM_B", req.vt_symbol)
        with runtime.mutex:
            receipt = runtime.market_receipts[key]
            runtime.market_receipts[key] = (receipt[0], receipt[1] - 120, *receipt[2:])
        assert g.client.get_market_data_state(*key)["state"] == "stale"
        assert main.get_tick(req.vt_symbol).last_price == 100
        # Negative check only on our in-memory, trading-disabled mock Runtime.
        for method in ("send_order", "cancel_order"):
            try:
                getattr(g.client, method)(None, "SIM_A", timeout=2000)
            except RemoteException as exc:
                assert "REAL_TRADING_DISABLED" in str(exc)
            else:
                raise AssertionError("trading not blocked")
    finally:
        g.client.wake_clients(timeout=1000)
        main.close()
    assert ("SIM_B", req.vt_symbol) in runtime.market_leases.pinned
    print(
        "official: contracts=2 positions=2 accounts/orders/trades=1/1/1; pinned=1; denied=2",
        flush=True,
    )


def check_identity(main, script):
    wait(lambda: len(main.get_all_trades()) == 2, "routed init")
    assert len(main.get_all_accounts()) == len(main.get_all_positions()) == 2
    orders = script.get_all_active_orders()
    assert {o.vt_orderid for o in orders} == {n + ".same.id" for n in NAMES}
    for o in orders:
        fills = script.get_trades(o.vt_orderid)
        assert [t.vt_tradeid for t in fills] == [o.gateway_name + ".fill.1"]
        assert fills[0].vt_symbol == o.vt_symbol


def attribution(script):
    # Explicit mock receipts, never inferred from a shared account or reference.
    bindings = {
        ("SIM_A", "USD", "SIM_A.same.id"): "natural",
        ("SIM_B", "USD", "SIM_B.same.id"): "stop",
    }
    seen = set()

    def attribute(trade, account):
        key = (trade.gateway_name, account, trade.vt_orderid)
        owner = bindings.get(key)
        fill = (trade.gateway_name, account, trade.vt_tradeid)
        if not owner or fill in seen:
            return None
        seen.add(fill)
        return owner

    for name, owner in zip(NAMES, ("natural", "stop")):
        fills = script.get_trades(name + ".same.id")
        assert len(fills) == 2
        for trade in fills:
            assert attribute(trade, None) is None
            assert attribute(trade, "other") is None
            assert attribute(trade, "USD") == owner
            assert attribute(trade, "USD") is None
    assert len(seen) == 4


def worker(root, mode, setting, signals):
    prepare(root)
    from trading_server.client import add_remote
    from vnpy.trader.engine import MainEngine
    from vnpy.trader.event import EVENT_TICK
    from vnpy_scripttrader import ScriptTraderApp
    from vnpy_scripttrader.engine import EVENT_SCRIPT_LOG

    main = MainEngine()
    lease = None
    try:
        gateways = [add_remote(main, name) for name in NAMES]
        for gateway in gateways:
            gateway.connect(setting)
        script = main.add_app(ScriptTraderApp)
        check_identity(main, script)
        script.mode, script.ui = mode, Snapshot(mode)
        script.inbox, script.failure = Queue(), None
        script.ready, script.first, script.observed, stop = signals
        error_logged = threading.Event()

        def receive(event):
            tick = event.data
            if tick.vt_symbol == SYMBOL and tick.gateway_name == "SIM_A":
                script.inbox.put(tick)

        def log(event):
            if "simulated failure" in event.data.msg:
                error_logged.set()

        main.event_engine.register(EVENT_TICK, receive)
        main.event_engine.register(EVENT_SCRIPT_LOG, log)
        client = gateways[0].client
        lease = client.acquire_market_data("SIM_A", SYMBOL, timeout=3000)["lease_id"]
        script.start_strategy(str(ROOT / "lab/observe.py"))
        thread = script.strategy_thread
        wait(lambda: len(main.get_all_trades()) == 4, "incremental trades")
        attribution(script)
        wait(lambda: stop.is_set() or not thread.is_alive(), "script exit", 30)
        if stop.is_set():
            assert thread.is_alive()
            script.stop_strategy()
            outcome = "stopped"
        else:
            assert script.strategy_active  # upstream flag stays true after thread exit
            if script.failure:
                assert script.failure == "ValueError" and error_logged.wait(3)
                outcome = "failed"
            else:
                assert script.observed.is_set()
                outcome = "finished"
            script.stop_strategy()
        assert not thread.is_alive() and not script.strategy_active
        script.ui.view["state"] = "异常" if outcome == "failed" else "已停止"
        if script.failure:
            script.ui.view["fault"] = script.failure
            script.ui.message("脚本异常", script.failure)
        script.ui.save(outcome)
    finally:
        try:
            if lease:
                result = client.release_market_data(lease, timeout=3000)
                assert result["released"]
        finally:
            main.close()


def pulse(gate, price):
    from vnpy.trader.constant import Exchange
    from vnpy.trader.object import TickData

    gate.on_tick(
        TickData(
            gateway_name="SIM_A",
            symbol="SIM_A_SYMBOL",
            exchange=Exchange.LOCAL,
            datetime=datetime.now(UTC),
            last_price=price,
        )
    )


def concurrent(root, runtime, setting):
    ctx = mp.get_context("spawn")
    signals = {m: [ctx.Event() for _ in range(4)] for m in MODES}
    jobs = {}
    gate = runtime.main.gateways["SIM_A"]
    released = []
    gate.unsubscribe = lambda req: released.append(req.vt_symbol)
    leases = runtime.market_leases
    try:
        for m in MODES:
            job = ctx.Process(target=worker, args=(root / m, m, setting, signals[m]))
            job.start()
            jobs[m] = job
        assert len({p.pid for p in jobs.values()}) == 4

        def barrier(i):
            for m, flags in signals.items():
                if not flags[i].is_set():
                    if jobs[m].exitcode is not None:
                        raise AssertionError(f"{m} exited before stage {i}")
                    return False
            return True

        wait(lambda: barrier(0), "workers ready", 35)
        assert len(leases.leases) == 4 and len(gate.subscriptions) == 1
        for trade in list(runtime.main.get_all_trades()):
            extra = copy(trade)
            extra.tradeid = "fill.2"
            extra.__post_init__()
            upstream = runtime.main.gateways[trade.gateway_name]
            upstream.on_trade(extra)
            upstream.on_trade(copy(extra))
        for i, price in enumerate((101, 102), 1):
            pulse(gate, price)
            wait(lambda i=i: barrier(i), "local cache")
        for m in ("natural", "failure"):
            jobs[m].join(12)
            assert jobs[m].exitcode == 0, m
        assert jobs["stop"].is_alive() and jobs["crash"].is_alive()
        assert len(leases.leases) == 2 and not released
        signals["stop"][3].set()
        jobs["stop"].join(10)
        assert jobs["stop"].exitcode == 0 and len(leases.leases) == 1 and not released
        jobs["crash"].kill()
        jobs["crash"].join(5)
        assert jobs["crash"].exitcode not in (None, 0)
        wait(lambda: released == [SYMBOL], "orphan lease expiry", 14)
        assert not leases.leases and not leases.upstream
        assert ("SIM_A", SYMBOL) not in runtime.market_receipts
        # Handoff without a subscription gap, then explicit last-reader release.
        rpc = runtime.rpc
        first = rpc.acquire_market_data("SIM_A", SYMBOL)["lease_id"]
        second = rpc.acquire_market_data("SIM_A", SYMBOL)["lease_id"]
        assert rpc.release_market_data(first)["upstream"] == "shared"
        assert rpc.release_market_data(second)["upstream"] == "release_requested"
        assert not rpc.release_market_data(second)["released"]
        assert released == [SYMBOL, SYMBOL] and not leases.upstream
        expected = ["finished", "failed", "stopped", "observed"]
        views = []
        for m, outcome in zip(MODES, expected):
            journal = load(root / m / "state.sqlite")
            assert [s for s, _ in journal] == ["ready", "observed"] + (
                [] if m == "crash" else [outcome]
            )
            view = journal[-1][1]
            assert view["id"] == m and view["series"][0][1] == [101, 102]
            assert view["completed"] == 2 and view["metrics"][0][1] == 102
            final, recovered = after_exit(root / m / "state.sqlite")
            assert final == ("interrupted" if m == "crash" else outcome)
            assert recovered["state"] == (
                "异常" if m in ("failure", "crash") else "已停止"
            )
            views.append(recovered)
        assert all(
            not g.requests and not g.cancels for g in runtime.main.gateways.values()
        )
        print(
            "routed: 4 PIDs x 2 gateways; 8 cache checks; 4 leases -> 1 upstream -> 1 unsubscribe"
        )
        print(
            "SQLite replay: finished failed stopped observed(orphan); mock orders/cancels=0/0"
        )
        if "--views" in sys.argv:
            print("VIEWS=" + json.dumps(views))
    finally:
        for job in jobs.values():
            if job.is_alive():
                job.kill()
            job.join(5)


def generation_change(runtime, setting):
    from trading_server.client import add_remote
    from vnpy.trader.engine import MainEngine

    main = MainEngine()
    try:
        g = add_remote(main, "SIM_A")
        g.connect(setting)
        wait(lambda: main.get_tick(SYMBOL), "initial snapshot")
        initial = main.get_tick(SYMBOL).last_price
        runtime.instance_id = "next-simulated-generation"
        pulse(runtime.main.gateways["SIM_A"], 103)
        wait(lambda: g.remote_status["state"] == "RESYNC_REQUIRED", "generation change")
        assert main.get_tick(SYMBOL).last_price == initial
        g.reconnect()
        wait(
            lambda: main.get_tick(SYMBOL) and main.get_tick(SYMBOL).last_price == 103,
            "resynchronized snapshot",
        )
        assert g.instance == runtime.instance_id
        print("generation: rejected foreign event; refreshed snapshot=103")
    finally:
        main.close()


def verify(root):
    from trading_server.service import Runtime

    cfg = configuration(root)
    runtime = Runtime(cfg)
    try:
        wait(lambda: len(runtime.main.get_all_positions()) == 2, "mock startup")
        seed(runtime)
        setting = dict(
            zip(
                ("主动请求地址", "推送订阅地址"), [cfg["rpc"]["rep"], cfg["rpc"]["pub"]]
            )
        )
        baseline(setting, runtime)
        concurrent(root, runtime, setting)
        generation_change(runtime, setting)
    finally:
        runtime.close()
        from vnpy.trader.logger import logger

        logger.remove()


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without -O")
    for package, pin in [
        ("vnpy", "4.5.0"),
        ("vnpy-rpcservice", "1.1.0"),
        ("vnpy-scripttrader", "1.2.0"),
    ]:
        assert version(package) == pin
    before = Path.cwd()
    with tempfile.TemporaryDirectory(prefix="strategy-lab-") as tmp:
        try:
            verify(Path(tmp))
        finally:
            os.chdir(before)
