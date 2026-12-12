"""Local simulation control. The browser gets a separate session capability."""

import json
import os
import sys
import time
from importlib.metadata import version
from importlib.resources import files
from uuid import uuid4

from common import DATA, ROOT, stamp
from trading_server.strategy_sim import database, digest, encode, sign, validate

PATH = DATA / "paper.sqlite"
CODE = ROOT / "app/paper.py"
DECL = ROOT / "app/paper.json"


def control():
    return bytes.fromhex(os.environ["PAPER_CONTROL"])


def browser_key():
    return sign(control(), ["browser", "paper-v1"])


def review():
    deps = {
        name: version(name)
        for name in (
            "vnpy",
            "vnpy-rpcservice",
            "vnpy-scripttrader",
            "pyzmq",
            "numpy",
            "pandas",
            "ta-lib",
            "psutil",
        )
    }
    deps["python"] = sys.version.split()[0]
    source = CODE.read_text(encoding="utf-8")
    scope = json.loads(DECL.read_text(encoding="utf-8"))
    validate(scope)
    code = {
        p.name: digest(p.read_text(encoding="utf-8"))
        for p in [
            ROOT / "app" / x
            for x in ("worker.py", "common.py", "store.py", "authorization.py")
        ]
    }
    code["rpc_client"] = digest(
        files("trading_server").joinpath("client.py").read_text(encoding="utf-8")
    )
    binding = {
        "source": digest(source),
        "dependencies": deps,
        "runner": code,
        "declaration": digest(scope),
    }
    return {"spec": {"binding": binding, "scope": scope}, "source": source}


def inspect_run(run, executing):
    import psutil
    from store import db

    with db() as c:
        row = c.execute("SELECT * FROM runs WHERE id=?", (run,)).fetchone()
    if not row or row["strategy"] != "paper" or row["ended"] or row["stop"]:
        return None
    try:
        binding = review()["spec"]["binding"]
        if digest(row["source"]) != binding["source"]:
            return None
        if row["pid"]:
            p = psutil.Process(row["pid"])
            if (
                p.create_time() != row["born"]
                or p.cmdline()[-1:] != [run]
                or p.status() == psutil.STATUS_ZOMBIE
            ):
                return None
            path = DATA / "runs" / run / f"run_{run}.py"
            if (executing or path.exists()) and digest(
                path.read_text(encoding="utf-8")
            ) != binding["source"]:
                return None
        elif executing or time.time() - row["started"] > 40:
            return None
        return binding
    except (OSError, ValueError, ImportError, psutil.Error):
        return None


def send(key, body):
    body = {**body, "deadline": time.time() + 8}
    with database(PATH) as c:
        seq = c.execute(
            "INSERT INTO inbox(body,mac) VALUES(?,?)", (encode(body), sign(key, body))
        ).lastrowid
    until = time.monotonic() + 9
    while time.monotonic() < until:
        with database(PATH) as c:
            result = c.execute(
                "SELECT result FROM inbox WHERE seq=?", (seq,)
            ).fetchone()[0]
        if result:
            return result
        time.sleep(0.1)
    # A lost reply never causes another send.
    return "UNKNOWN"


def attach(engine, rid):
    key = bytes.fromhex(os.environ.pop("PAPER_RUN_KEY"))
    scope = review()["spec"]["scope"]

    def authorized():
        with database(PATH) as c:
            grant = c.execute("SELECT * FROM grants WHERE run=?", (rid,)).fetchone()
            return (
                grant and grant["status"] == "ACTIVE" and grant["until"] > time.time()
            )

    def intent(action, **values):
        body = {k: scope[k] for k in ("gateway", "account", "symbol")}
        body.update(run=rid, action=action, nonce=uuid4().hex, **values)
        result = send(key, body)
        if not result.startswith(scope["gateway"] + ".paper."):
            raise RuntimeError("交易请求未确认，禁止重放 · " + result)
        return result

    engine.authorized = authorized
    engine.intent = intent


def project(s):
    s["paper"] = True
    s["risk"] = ["尚未授权", "未查询", "无"]
    if not s.get("start") or not PATH.exists():
        return
    labels = {"OPEN": "活动", "CANCELLED": "已撤销", "FILLED": "已成交"}
    with database(PATH) as c:
        run = s["id"]
        grant = c.execute("SELECT * FROM grants WHERE run=?", (run,)).fetchone()
        if not grant:
            s["risk"] = ["未确认", "未确认", "待核对"]
            return
        orders = c.execute(
            "SELECT * FROM orders WHERE run=? ORDER BY placed", (run,)
        ).fetchall()
        total = c.execute(
            "SELECT coalesce(sum(qty),0) FROM orders WHERE state='FILLED'"
        ).fetchone()[0]
        s["grant"] = (
            grant["status"]
            if grant["until"] > time.time() or grant["status"] != "ACTIVE"
            else "EXPIRED"
        )
        s["until"] = stamp(grant["until"])
        s["orders"] = [
            [o["oid"], "买入", o["qty"], o["price"], labels[o["state"]]] for o in orders
        ]
        s["fills"] = [
            [stamp(o["placed"]), o["oid"], o["qty"], o["fill"]]
            for o in orders
            if o["fill"]
        ]
        active = [o for o in orders if o["state"] == "OPEN"]
        qty = sum(o["qty"] for o in orders if o["fill"])
        s["risk"] = [
            f"多 {qty} 手" if qty else "0 手",
            f"模拟多 {total} 手",
            f"{len(active)} 笔"
            + "".join(f" · 买 {o['qty']} 手 @ {o['price']}" for o in active),
        ]
        if c.execute(
            "SELECT 1 FROM requests WHERE run=? AND result='UNKNOWN'", (run,)
        ).fetchone():
            s.update(
                fault="存在未知执行结果",
                faultHint="仅展示已核实记录，需核对成交及委托，不自动重试",
            )
            s["risk"][2] += " · 另有未确认请求"
