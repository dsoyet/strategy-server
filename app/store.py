import json
import os
import sqlite3
from contextlib import contextmanager
from time import time
from uuid import uuid4

from common import DATA, ROOT, VERSION, stamp

# Only packaged exercises can be started. No executable input from HTTP.
CATALOG = {
    "watch": ("模拟价格跟踪", "长期", 0),
    "sample": ("行情采样", "一次性", 8),
    "fault": ("异常恢复演练", "一次性", 4),
    "paper": ("限价交易演练", "一次性", 0),
}
RESULTS = {
    "finished": "自然结束",
    "failed": "脚本异常",
    "stopped": "手动停止",
    "interrupted": "进程意外退出",
    "startup_failed": "启动失败",
}


@contextmanager
def db(write=False):
    con = sqlite3.connect(DATA / "manager.sqlite", timeout=5)
    con.row_factory = sqlite3.Row
    try:
        with con:
            con.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield con
    finally:
        con.close()


def init():
    with db() as c:
        c.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS runs (
            id TEXT PRIMARY KEY, strategy TEXT, version TEXT, source TEXT,
            started REAL, ended REAL, outcome TEXT, archived INTEGER DEFAULT 0,
            stop REAL, pid INTEGER, born REAL, heartbeat REAL, unit TEXT,
            param INTEGER, snapshot TEXT DEFAULT '{}');
        CREATE UNIQUE INDEX IF NOT EXISTS active ON runs(strategy) WHERE ended IS NULL;
        CREATE TABLE IF NOT EXISTS settings (strategy TEXT PRIMARY KEY, value INTEGER);
        CREATE TABLE IF NOT EXISTS records (
            seq INTEGER PRIMARY KEY, run TEXT, at REAL, kind TEXT, text TEXT);
        CREATE INDEX IF NOT EXISTS timeline ON records(run,seq);
        """)


def record(c, rid, text, kind="event"):
    c.execute(
        "INSERT INTO records(run,at,kind,text) VALUES (?,?,?,?)",
        (rid, time(), kind, text),
    )


def reserve(c, key, approval=None):
    if key not in CATALOG:
        raise ValueError("未知策略")
    if key == "paper":
        if not approval:
            raise ValueError("需要独立授权")
        rid, source = approval["run"], approval["source"]
    else:
        rid = uuid4().hex
        source = (ROOT / "app/observer.py").read_text(encoding="utf-8")
    param = c.execute("SELECT value FROM settings WHERE strategy=?", (key,)).fetchone()
    c.execute(
        "INSERT INTO runs(id,strategy,version,source,started,param) VALUES (?,?,?,?,?,?)",
        (rid, key, VERSION, source, time(), param[0] if param else CATALOG[key][2]),
    )
    record(c, rid, "启动策略")
    return rid


def finish(rid, outcome, detail=""):
    with db(True) as c:
        if c.execute(
            "UPDATE runs SET ended=?,outcome=? WHERE id=? AND ended IS NULL",
            (time(), outcome, rid),
        ).rowcount:
            record(c, rid, RESULTS[outcome])
            if detail:
                record(c, rid, detail, "log")


def rows(c):
    return c.execute("SELECT * FROM runs ORDER BY started DESC").fetchall()


def project():
    now = time()
    with db() as c:
        config = dict(c.execute("SELECT strategy,value FROM settings"))
        items = []
        seen = set()
        for row in [
            *rows(c),
            *(
                {"strategy": k, "id": None}
                for k in CATALOG
                if k != "paper" or os.getenv("PAPER_CONTROL")
            ),
        ]:
            key, rid = row["strategy"], row["id"]
            name, kind, default = CATALOG[key]
            archived = bool(rid and row["archived"])
            if not archived:
                if not rid and key in seen:
                    continue
                seen.add(key)
            param = row["param"] if rid else config.get(key, default)
            s = {
                "id": rid or key,
                "key": key,
                "name": name,
                "kind": kind,
                "state": "已停止",
                "age": "待启动",
                "risk": ["无交易权限", "未查询", "0 笔策略委托"],
                "log": "",
                "source": row["source"]
                if rid
                else (ROOT / "app/observer.py").read_text(encoding="utf-8"),
            }
            if param:
                s["param"] = ["采样笔数", param]
                if not archived and config.get(key, param) != param:
                    s["next"] = config[key]
            if rid:
                s.update(json.loads(row["snapshot"]))
                s["start"] = stamp(row["started"])
                s["version"] = row["version"]
                s["alive"] = row["ended"] is None
                if row["ended"]:
                    s.update(
                        end=stamp(row["ended"]),
                        age=stamp(row["ended"]),
                        result=RESULTS[row["outcome"]],
                        state="已归档" if archived else "已停止",
                    )
                    s.pop("fault", None)
                    if row["outcome"] in ("failed", "interrupted", "startup_failed"):
                        s["fault"] = s["result"]
                else:
                    if not s.get("stage"):
                        s.update(stage="启动中", message="等待策略进程和行情连接")
                    age = int(now - row["started"])
                    s["age"] = f"{age // 60}分{age % 60}秒"
                    s["state"] = "异常" if s.get("fault") else "运行中"
                    s["health"] = "心跳正常" if row["heartbeat"] else "启动中"
                    if row["heartbeat"] and now - row["heartbeat"] > 5:
                        s.update(
                            health="心跳超时",
                            state="异常",
                            rpc=False,
                            fault="状态更新超时",
                            message="等待进程恢复",
                            stage="暂停判断",
                        )
                    if row["stop"]:
                        s.update(
                            health="停止中", message="等待进程退出", stage="停止中"
                        )
                for kind, limit in (("event", 12), ("log", 50)):
                    data = c.execute(
                        "SELECT at,text FROM records WHERE run=? AND kind=? ORDER BY seq DESC LIMIT ?",
                        (rid, kind, limit),
                    ).fetchall()
                    if kind == "event":
                        s["events"] = [[stamp(t), x] for t, x in data]
                    else:
                        s["log"] = "\n".join(
                            stamp(t) + " " + x for t, x in reversed(data)
                        )
            if key == "paper":
                from authorization import CODE
                from authorization import project as paper_view

                if not rid:
                    s["source"] = CODE.read_text(encoding="utf-8")
                paper_view(s)
            items.append(s)
        return items
