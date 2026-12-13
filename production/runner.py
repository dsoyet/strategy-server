"""One trusted, root-provisioned script per independent systemd identity."""

import json
import os
import signal
import sqlite3
import sys
import threading
from datetime import datetime
from pathlib import Path
from time import time

from trading_server.bootstrap import prepare

home = Path.cwd()
prepare(home)
from trading_server.client import add_remote
from vnpy.trader.engine import MainEngine
from vnpy_scripttrader import ScriptTraderApp

address = "tcp://" + os.environ["RPC_HOST"]
slot = (Path("/etc/strategy") / sys.argv[1]).resolve(strict=True)
manifest = json.loads((slot / "manifest.json").read_text())
from production.admin import validate

gate = manifest["gateway"]

if (
    validate(
        {k: v for k, v in manifest.items() if k != "version"},
        (slot / "program.py").read_text(),
        gate,
    )
    != manifest["version"]
):
    raise RuntimeError("version mismatch")
from production.markets import Markets, StopEvent
from production.orders import receipt, reconcile
from production.state import Checkpoint

stop = StopEvent()
signal.signal(signal.SIGTERM, lambda *_: stop.set())
db = sqlite3.connect(
    home / "history.sqlite", isolation_level=None, check_same_thread=False
)
(home / "history.sqlite").chmod(0o600)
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
resume = os.environ.get("STRATEGY_RESUME")
checkpoint = Checkpoint(
    db, lock, sys.argv[1], slot.name, manifest["version"], view["run"], resume
)
view["hasState"] = checkpoint.saved_run is not None


def change_state(operation, *args):
    with lock:
        operation(*args)
        available = checkpoint.saved_run is not None
        if view["hasState"] != available:
            publish(hasState=available)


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


def run():
    main = MainEngine()
    gateway = add_remote(main, gate)
    engine = main.add_app(ScriptTraderApp)
    book = Markets(manifest, gateway, engine, stop, event, publish, address)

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
        publish(**changes, rpc=book.online)

    from production.channel import attach

    db.execute(
        "CREATE TABLE IF NOT EXISTS submissions(installation TEXT, run TEXT, receipt TEXT)"
    )
    receipts = view["receipts"] = [
        json.loads(row[0])
        for row in db.execute(
            "SELECT receipt FROM submissions WHERE installation=? ORDER BY rowid",
            (slot.name,),
        )
    ]
    previous = home / "view.json"
    if receipts and previous.exists():
        try:
            last = json.loads(previous.read_bytes())
            if last.get("installation") == slot.name:
                saved = {(r["run"], r["id"]): r for r in last.get("receipts", [])}
                receipts[:] = [saved.get((r["run"], r["id"]), r) for r in receipts]
        except (OSError, ValueError):
            pass

    def record(oid, req, sent, account, rejected):
        row = receipt(view["run"], account, oid, req, sent, rejected)
        with lock:
            db.execute(
                "INSERT INTO submissions VALUES(?,?,?)",
                (slot.name, view["run"], json.dumps(row)),
            )
            receipts.append(row)
            publish()

    def refresh():
        if receipts:
            try:
                with lock:
                    reconcile(
                        receipts,
                        gate,
                        gateway.remote_status.get("trading_account"),
                        main.get_all_orders(),
                        main.get_all_trades(),
                        time(),
                    )
            except Exception:
                print("委托与成交快照暂不可用", flush=True)

    attach(engine, gateway, record)
    engine.save_state = lambda state: change_state(checkpoint.save_state, state)
    engine.load_state = checkpoint.load_state
    engine.clear_state = lambda: change_state(checkpoint.clear_state)
    engine.quotes = book.quotes
    engine.wait_quote = book.wait_quote
    engine.subscribe = book.subscribe
    engine.market_state = book.market_state
    engine.ui = ui
    engine.event = event
    engine.stopping = stop
    engine.program_path = slot / "program.py"
    failed = []

    def log(msg):
        if sys.exc_info()[0]:
            failed.append(True)
            publish(fault="策略脚本异常")
        event(str(msg)[-2000:])

    engine.write_log = log
    db.execute(
        "create table if not exists runs(id TEXT PRIMARY KEY,version TEXT,start INTEGER,finish INTEGER,result TEXT)"
    )
    db.execute(
        "insert into runs(id,version,start) values(?,?,unixepoch())",
        (view["run"], manifest["version"]),
    )
    event(manifest["version"][:12] + (" · 恢复运行" if resume else " · 全新启动"))
    try:
        book.start()
        if not stop.is_set():
            engine.start_strategy(str(Path(__file__).with_name("bridge.py")))
        while engine.strategy_thread and engine.strategy_thread.is_alive():
            if stop.is_set():
                engine.strategy_active = False
            refresh()
            publish()
            engine.strategy_thread.join(1)
    except Exception as exc:
        failed.append(True)
        event(str(exc))
        publish(fault="启动或通信异常")
    finally:
        if engine.strategy_thread and engine.strategy_thread.is_alive():
            stop.set()
        engine.stop_strategy()
        refresh()
        book.close()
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
