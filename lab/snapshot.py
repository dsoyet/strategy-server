"""Small, per-run UI journal for the isolated experiment."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path


class Snapshot:
    def __init__(self, run, path=Path("state.sqlite")):
        self.path = path
        self.view = {
            "id": run,
            "name": "行情观察 · " + run,
            "kind": "一次性",
            "age": "模拟运行",
            "state": "运行中",
            "log": "",
            "source": "只读行情观察",
            "risk": ["无策略委托", "模拟账户，未分配", "0 笔策略委托"],
        }

    def metric(self, label, value, unit=""):
        self.view.setdefault("metrics", []).append([label, value, unit])

    def step(self, label, completed=False):
        steps = self.view.setdefault("steps", [])
        done = self.view.setdefault("completed", 0)
        if completed and done != len(steps):
            raise ValueError("completed steps must be a prefix")
        steps.append(label)
        self.view["completed"] += int(completed)

    def chart(self, name, samples, window):
        self.view.setdefault("series", []).append([name, samples])
        self.view["window"] = window

    def message(self, stage, text):
        self.view.update(stage=stage, message=text)

    def save(self, outcome):
        payload = json.dumps(self.view, ensure_ascii=False, allow_nan=False)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS journal (seq INTEGER PRIMARY KEY, "
                "outcome TEXT NOT NULL, payload TEXT NOT NULL)"
            )
            db.execute(
                "INSERT INTO journal(outcome,payload) VALUES (?,?)", (outcome, payload)
            )


def load(path):
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        return [
            (state, json.loads(data))
            for state, data in db.execute(
                "SELECT outcome,payload FROM journal ORDER BY seq"
            )
        ]


def after_exit(path):
    """Only call after the supervisor has confirmed this exact process exited."""
    outcome, view = load(path)[-1]
    if outcome not in {"finished", "stopped", "failed"}:
        view.update(
            state="异常",
            fault="进程意外退出",
            stage="运行中断",
            message="缺少结束记录，需核对最后快照、持仓及委托",
        )
        return "interrupted", view
    return outcome, view
