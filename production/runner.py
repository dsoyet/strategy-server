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
from types import SimpleNamespace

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


def denied(*args, **kwargs):
    raise PermissionError("READ_ONLY")


def authorize():
    from trading_server.strategy_protocol import StrategyClient

    from production.review import binding

    channel = os.environ.get("STRATEGY_CHANNEL")
    from production.channel import config

    identity = binding(manifest, sys.argv[1], view["run"], view["version"])
    client = (
        StrategyClient.from_file(channel, identity)
        if channel
        else StrategyClient(config(), identity)
    )
    result = client.call(
        "register",
        review=client.review,
        source=(slot / "program.py").read_text(),
        metadata={k: v for k, v in manifest.items() if k != "version"},
        resume=bool(resume),
    )
    publish(
        authorization="等待授权",
        stage="等待授权",
        message="请在详情页确认本次权限",
        reviewId=result["expected"],
        dependencies=identity["dependencies"],
        resuming=bool(resume),
        execution=result["execution"],
    )
    from time import monotonic

    deadline = monotonic() + 600
    while not stop.is_set():
        if monotonic() >= deadline:
            client.call("retire")
            raise PermissionError("REVIEW_TIMEOUT")
        try:
            publish()
            result = client.call("check")
            publish(
                authorization="已授权",
                until=result["expires"],
                stage="运行中",
                message="已授权，等待策略更新",
            )
            return client
        except PermissionError as exc:
            if str(exc) != "NO_GRANT":
                raise
        stop.wait(2)
    client.call("retire")
    return None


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

    def accounts():
        if "account.read" not in manifest["permissions"]:
            raise PermissionError("account.read")
        return tuple(
            a for a in engine.get_all_accounts() or () if a.gateway_name == gate
        )

    stream = book.quotes()
    engine.observer = SimpleNamespace(
        save_state=lambda state: change_state(checkpoint.save_state, state),
        load_state=checkpoint.load_state,
        clear_state=lambda: change_state(checkpoint.clear_state),
        quotes=lambda: stream,
        wait_quote=book.wait_quote,
        get_tick=book.get_tick,
        market_state=book.market_state,
        ui=ui,
        event=event,
        get_all_accounts=accounts,
        stopping=stop,
    )
    engine.observer.isolated_source = (slot / "program.py").read_text()
    engine.send_order = engine.cancel_order = main.send_order = main.cancel_order = (
        gateway.send_order
    ) = gateway.cancel_order = denied
    failed = []

    def log(msg):
        if sys.exc_info()[0]:
            failed.append(True)
            event("策略脚本异常 " + type(sys.exc_info()[1]).__name__)

    engine.write_log = log
    db.execute(
        "create table if not exists runs(id TEXT PRIMARY KEY,version TEXT,start INTEGER,finish INTEGER,result TEXT)"
    )
    db.execute(
        "insert into runs(id,version,start) values(?,?,unixepoch())",
        (view["run"], manifest["version"]),
    )
    mode = "申请授权" if "account" in manifest else "只读启动"
    event(
        mode
        + " · "
        + manifest["version"][:12]
        + (" · 恢复运行" if resume else " · 全新启动")
    )
    try:
        client = None
        if "account" in manifest:
            client = authorize()
            if client:
                engine.observer.get_all_accounts = lambda: client.read("accounts")[
                    "items"
                ]
                if resume and "submit" in manifest["permissions"]:
                    from production.state import reconcile

                    reconcile(engine.observer, client, checkpoint.saved_run, event)
                else:
                    engine.observer.read = client.read
                    engine.observer.submit = client.submit
                    engine.observer.cancel = client.cancel
                engine.observer.operation = client.operation
        if not stop.is_set():
            engine.start_strategy(str(Path(__file__).with_name("bridge.py")))
        while engine.strategy_thread and engine.strategy_thread.is_alive():
            if client:
                client.call("check")
            publish()
            engine.strategy_thread.join(1)
    except Exception as exc:
        failed.append(True)
        reason = {
            "EXECUTION_DISABLED": "实盘执行已关闭",
            "RECOVERY_READ_REQUIRED": "恢复缺少持仓、委托或成交读取权限",
            "EXPIRED": "授权过期",
            "REVOKED": "授权已撤销",
            "DENIED": "授权被拒绝",
            "REVIEW_TIMEOUT": "审核超时",
            "ACCOUNT_NOT_READY": "账户核验失败",
            "RECOVERY_REQUIRES_REVIEW": "恢复核对未通过",
            "STRATEGY_DISABLED": "交易授权未开放",
        }.get(str(exc), "授权或通信异常")
        event(reason + "，停止策略，不自动撤单或平仓")
        publish(
            fault=reason,
            authorization="不可用",
        )
    finally:
        if client:
            try:
                client.call("retire")
            except Exception:
                event("授权回收未确认，需在交易服务端核验")
        if engine.strategy_thread and engine.strategy_thread.is_alive():
            stop.set()
        engine.stop_strategy()
        book.close()
        if "account" in manifest:
            publish(authorization="已停止")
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
