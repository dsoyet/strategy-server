"""One run, one ScriptTrader, one local OMS. No live broker setting."""

import json
import os
import sys
import threading
import traceback
from queue import Empty, Queue
from time import monotonic, time

from common import DATA, GATE, SYMBOL, endpoints
from store import db, finish, record


class UI:
    def __init__(self, rid):
        self.rid = rid
        self.view = {}
        self.phase = None

    def metric(self, label, value, unit=""):
        self.view.setdefault("metrics", []).append([label, value, unit])

    def step(self, label, done=False):
        self.view.setdefault("steps", []).append(label)
        self.view["completed"] = self.view.get("completed", 0) + int(done)

    def message(self, stage, text):
        self.view.update(stage=stage, message=text)

    def chart(self, label, values, window):
        self.view.setdefault("series", []).append([label, values])
        self.view["window"] = window

    def log(self, text):
        with db(True) as c:
            record(c, self.rid, text, "log")

    def event(self, text):
        with db(True) as c:
            record(c, self.rid, text)

    def table(self, labels, rows):
        self.view["table"] = [labels, rows]

    def publish(self, fault=None, rpc=True):
        phase = fault or self.view["stage"]
        if fault:
            self.view["fault"] = fault
        self.view["rpc"] = rpc
        with db(True) as c:
            if phase != self.phase:
                record(c, self.rid, phase)
                self.phase = phase
            c.execute(
                "UPDATE runs SET snapshot=?,heartbeat=? WHERE id=? AND ended IS NULL",
                (json.dumps(self.view, allow_nan=False), time(), self.rid),
            )
        self.view = {}


def quotes(engine, gateway, inbox):
    from vnpy.rpc.client import RemoteException
    from zmq import ZMQError

    ui = engine.ui
    lease = None
    renew = 0
    last = 0
    connected = False
    try:
        while engine.strategy_active:
            try:
                if not connected:
                    ui.message("重新连接", "等待交易服务与行情快照")
                    ui.publish("行情连接中", False)
                    if hasattr(gateway, "connection_setting"):
                        gateway.connection_setting = endpoints()
                        gateway.reconnect()
                    else:
                        gateway.connect(endpoints())
                    connected = True
                    renew = 0
                    ui.log("RPC 快照已同步")
                if gateway.remote_status["state"] != "READY":
                    raise ConnectionError("gateway unavailable")
                if monotonic() >= renew:
                    old = lease
                    started = monotonic()
                    lease = gateway.client.acquire_market_data(
                        GATE, SYMBOL, timeout=1500
                    )
                    renew = started + lease["idle_seconds"] / 2
                    if old:
                        gateway.client.release_market_data(
                            old["lease_id"], timeout=1500
                        )
                    if not old or not engine.renewed:
                        ui.log("行情租约已续期" if old else "已取得行情租约")
                    engine.renewed = bool(old)
            except (RemoteException, ZMQError, RuntimeError, OSError) as exc:
                ui.log("RPC 连接中断 · " + type(exc).__name__)
                ui.message("暂停采样", "等待行情服务恢复并重新核对快照")
                ui.publish("RPC 连接中断", False)
                connected = False
                lease = None  # any uncertain lease expires at the server
                engine.stopping.wait(1)
                continue
            try:
                received = inbox.get(timeout=0.4)
            except Empty:
                received = None
            if not engine.strategy_active:
                break
            if received and monotonic() - received < 3:
                tick = engine.get_tick(SYMBOL)
                if (
                    tick
                    and tick.gateway_name == GATE
                    and tick.datetime
                    and tick.datetime.utcoffset() is not None
                    and 0 <= time() - tick.datetime.timestamp() < 3
                    and tick.last_price > 0
                    and tick.datetime.timestamp() > last
                ):
                    last = tick.datetime.timestamp()
                    yield tick
                    continue
            if time() - last >= 3 and ui.phase != "行情过期":
                ui.message("暂停采样", "等待 3 秒内的新报价")
                ui.publish("行情过期")
    finally:
        if lease:
            try:
                gateway.client.release_market_data(lease["lease_id"], timeout=1500)
                ui.log("已释放行情租约")
            except (RemoteException, ZMQError, OSError):
                ui.log("释放未确认，等待租约超时")


def execute(row, home):
    from trading_server.bootstrap import prepare

    prepare(home)
    from trading_server.client import add_remote
    from vnpy.trader.engine import MainEngine
    from vnpy.trader.event import EVENT_TICK
    from vnpy_scripttrader import ScriptTraderApp
    from vnpy_scripttrader.engine import EVENT_SCRIPT_LOG

    rid = row["id"]
    main = MainEngine()
    errors = []
    outcome = "failed"
    try:
        g = add_remote(main, GATE)
        engine = main.add_app(ScriptTraderApp)
        engine.ui = UI(rid)
        engine.limit = row["param"]
        engine.renewed = False
        engine.exercise_failure = row["strategy"] == "fault"
        engine.stopping = threading.Event()
        inbox = Queue()

        def receive(event):
            if event.data.gateway_name == GATE and event.data.vt_symbol == SYMBOL:
                inbox.put(monotonic())

        def log(event):
            engine.ui.log(event.data.msg)

        main.event_engine.register(EVENT_TICK, receive)
        main.event_engine.register(EVENT_SCRIPT_LOG, log)
        stream = quotes(engine, g, inbox)
        engine.quotes = lambda: stream
        if row["strategy"] == "paper":
            from authorization import attach

            attach(engine, rid)
        # ScriptTrader imports by basename. Do not resolve app/observer.py on reload.
        path = home / f"run_{rid}.py"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(row["source"], encoding="utf-8")
        tmp.replace(path)
        # Capture exceptions at the official thread boundary, including import errors.
        original = engine.write_log

        def capture(msg):
            if sys.exc_info()[0] is not None:
                errors.append(traceback.format_exc())
            original(msg)

        engine.write_log = capture
        engine.start_strategy(str(path))
        thread = engine.strategy_thread
        while thread.is_alive():
            with db(True) as c:
                stop = c.execute(
                    "UPDATE runs SET heartbeat=? WHERE id=? RETURNING stop",
                    (time(), rid),
                ).fetchone()[0]
            if stop:
                engine.stopping.set()
                engine.stop_strategy()
                outcome = "stopped"
                break
            thread.join(0.5)
        else:
            outcome = "finished"
        stream.close()
        engine.stop_strategy()
        module = sys.modules.get(path.stem)
        if not module or os.path.realpath(module.__file__) != str(path.resolve()):
            errors.append("未加载本次运行的策略快照")
    finally:
        main.close()
    if errors:
        return "failed", errors[-1]
    return outcome, ""


def main(rid):
    import psutil

    home = DATA / "runs" / rid
    with db(True) as c:
        row = c.execute(
            "UPDATE runs SET pid=?,born=?,heartbeat=? WHERE id=? AND pid IS NULL AND ended IS NULL RETURNING *",
            (os.getpid(), psutil.Process().create_time(), time(), rid),
        ).fetchone()
    if row is None:
        raise SystemExit(2)
    try:
        home.mkdir(parents=True)
        outcome, detail = execute(row, home)
    except Exception:  # noqa: BLE001 — persist the terminal exception at the process boundary
        outcome, detail = "failed", traceback.format_exc()
    finish(rid, outcome, detail)
    if outcome == "failed":
        raise SystemExit(1)


if __name__ == "__main__":
    main(sys.argv[1])
