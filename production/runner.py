"""One trusted, root-provisioned script per independent systemd identity."""

import json
import os
import signal
import sqlite3
import sys
import threading
from types import SimpleNamespace
from datetime import datetime
from pathlib import Path
from time import monotonic, time

from trading_server.bootstrap import prepare

home = Path.cwd()
prepare(home)
from trading_server.client import add_remote
from vnpy.trader.engine import MainEngine
from vnpy_scripttrader import ScriptTraderApp

gate = os.environ["GATE"]
address = "tcp://" + os.environ["RPC_HOST"]
slot = (Path("/etc/strategy") / sys.argv[1]).resolve(strict=True)
manifest = json.loads((slot / "manifest.json").read_text())
from production.admin import validate

if (
    validate(
        {k: v for k, v in manifest.items() if k != "version"},
        (slot / "program.py").read_text(),
        gate,
    )
    != manifest["version"]
):
    raise RuntimeError("version mismatch")
symbol = manifest["symbol"]
stop = threading.Event()
signal.signal(signal.SIGTERM, lambda *_: stop.set())
db = sqlite3.connect(
    home / "history.sqlite", isolation_level=None, check_same_thread=False
)
db.execute("create table if not exists events(at INTEGER,event TEXT)")
view = {
    "start": datetime.now().strftime("%m-%d %H:%M:%S"),
    "version": os.environ["REVISION"],
    "events": [],
    "installation": slot.name,
    "strategyVersion": manifest["version"],
    "run": os.environ["INVOCATION_ID"],
    "rpc": False,
}
lock = threading.RLock()


def publish(**changes):
    with lock:
        view.update(
            changes, heartbeat=time(), updated=datetime.now().strftime("%m-%d %H:%M:%S")
        )
        tmp = home / "view.tmp"
        tmp.write_text(json.dumps(view, allow_nan=False))
        # DynamicUser maps owners to nobody outside its mount. Only the
        # Manager has a read-only bind of the private parent (host mode 0700).
        tmp.chmod(0o644)
        tmp.replace(home / "view.json")


def event(text):
    with lock:
        print(text, flush=True)
        db.execute("insert into events values(unixepoch(),?)", (text,))
        view["events"] = (
            view["events"] + [[datetime.now().strftime("%H:%M:%S"), text]]
        )[-10:]
        publish(log="\n".join(" ".join(x) for x in view["events"]))


def denied(*args, **kwargs):
    raise PermissionError("READ_ONLY")


def quotes(engine, gateway):
    last = renew = 0
    lease = None
    online = False
    while not stop.is_set():
        try:
            if not online:
                if hasattr(gateway, "connection_setting"):
                    gateway.reconnect()
                else:
                    gateway.connect(
                        {
                            "主动请求地址": address + ":4101",
                            "推送订阅地址": address + ":4102",
                        }
                    )
                online = True
                event("RPC 快照同步")
            if gateway.remote_status["state"] != "READY":
                raise ConnectionError()
            if monotonic() >= renew:
                old = lease
                started = monotonic()
                lease = gateway.client.acquire_market_data(
                    gate, symbol, True, timeout=2500
                )
                engine.lease = lease["lease_id"]
                renew = started + lease["idle_seconds"] / 2
                if old:
                    gateway.client.release_market_data(old["lease_id"], timeout=1500)
                    if not view.get("renewed"):
                        event("行情租约已续期")
                        publish(renewed=True)
                else:
                    event("行情租约已取得")
            tick = engine.get_tick(symbol)
            if (
                tick
                and tick.gateway_name == gate
                and tick.datetime
                and tick.datetime.utcoffset() is not None
                and tick.last_price > 0
                and 0 <= time() - tick.datetime.timestamp() < 3
            ):
                if tick.datetime.timestamp() > last:
                    last = tick.datetime.timestamp()
                    yield tick
            elif view.get("fault") != "行情过期":
                publish(
                    fault="行情过期",
                    rpc=True,
                    stage="暂停采样",
                    message="等待 3 秒内的新报价",
                    metrics=[],
                    series=[],
                )
            stop.wait(0.25)
        except Exception as exc:
            if online or view.get("rpc") or not view.get("fault"):
                event("连接或租约中断 " + type(exc).__name__)
            publish(
                rpc=False,
                fault="连接或租约中断",
                stage="等待恢复",
                message="重新核对网关和订阅",
                metrics=[],
                series=[],
            )
            online = False
            renew = 0
            stop.wait(3)


def run():
    main = MainEngine()
    gateway = add_remote(main, gate)
    engine = main.add_app(ScriptTraderApp)
    engine.lease = None

    def ui(**changes):
        if changes.keys() - {
            "stage",
            "message",
            "metrics",
            "series",
            "window",
            "steps",
            "completed",
            "table",
        }:
            raise ValueError("invalid UI fields")
        publish(**changes, rpc=True, fault=None)

    def accounts():
        if "account.read" not in manifest["permissions"]:
            raise PermissionError("account.read")
        return tuple(
            a for a in engine.get_all_accounts() or () if a.gateway_name == gate
        )

    stream = quotes(engine, gateway)
    engine.observer = SimpleNamespace(
        quotes=lambda: stream,
        ui=ui,
        event=event,
        get_all_accounts=accounts,
        stopping=stop,
    )
    engine.send_order = engine.cancel_order = main.send_order = main.cancel_order = (
        gateway.send_order
    ) = gateway.cancel_order = denied
    failed = []

    def log(msg):
        if sys.exc_info()[0]:
            failed.append(True)
            event("策略脚本异常 " + type(sys.exc_info()[1]).__name__)

    engine.write_log = log
    sys.path.insert(0, str(slot))
    db.execute(
        "create table if not exists runs(id TEXT PRIMARY KEY,version TEXT,start INTEGER,finish INTEGER,result TEXT)"
    )
    db.execute(
        "insert into runs(id,version,start) values(?,?,unixepoch())",
        (view["run"], manifest["version"]),
    )
    event("只读启动 · " + manifest["version"][:12])
    try:
        engine.start_strategy(str(Path(__file__).with_name("bridge.py")))
        while engine.strategy_thread.is_alive():
            publish()
            engine.strategy_thread.join(1)
    finally:
        if engine.strategy_thread and engine.strategy_thread.is_alive():
            stop.set()
        engine.stop_strategy()
        if engine.lease:
            try:
                status = gateway.client.release_market_data(engine.lease, timeout=2000)
                event("租约释放 " + status["upstream"])
            except Exception:
                event("释放未确认，等待超时")
        main.close()
    publish(
        result="异常退出" if failed else "已停止" if stop.is_set() else "正常结束",
        rpc=False,
    )
    db.execute(
        "update runs set finish=unixepoch(),result=? where id=?",
        (view["result"], view["run"]),
    )
    return int(bool(failed))


if __name__ == "__main__":
    sys.exit(run())
