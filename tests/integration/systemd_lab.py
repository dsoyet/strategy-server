"""Run only inside a disposable systemd guest containing /src and headless dependencies."""

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import requests

base = "http://127.0.0.1:8766"
api = base + "/api/"
temp = tempfile.TemporaryDirectory()
home = Path(temp.name)
os.environ["STRATEGY_HOME"] = str(home / "state")
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
services = []


def run(*args):
    return subprocess.check_output(
        args, text=True, stderr=subprocess.STDOUT, timeout=15
    ).strip()


def start(name, path):
    unit = "lab3a-" + name
    run(
        "systemd-run",
        "--collect",
        "--unit=" + unit,
        "--setenv=STRATEGY_HOME",
        "--setenv=PYTHONPATH",
        "--setenv=PYTHONDONTWRITEBYTECODE",
        sys.executable,
        str(path),
    )
    services.append(unit)


def wait(fn, timeout=35):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            result = fn()
            if result:
                return result
        except requests.ConnectionError:
            pass
        time.sleep(0.3)
    raise TimeoutError(str(fn.__code__.co_firstlineno))


def state():
    data = requests.get(api + "state", timeout=3).json()
    if data["error"]:
        raise RuntimeError(data["error"])
    return data


def item(rid):
    return next(s for s in state()["items"] if s["id"] == rid)


def post(path):
    r = requests.post(
        api + path, headers={"Origin": base, "X-Strategy": "local"}, timeout=14
    )
    r.raise_for_status()
    return r.json()["id"]


def identity(rid):
    return run(
        "systemctl",
        "show",
        "strategy-" + rid,
        "-p",
        "MainPID",
        "-p",
        "ExecMainStartTimestampMonotonic",
        "-p",
        "ActiveState",
    )


def count():
    return int(item(rid).get("metrics", [[0, 0], [0, 0]])[1][1])


def version(name):
    path = home / name
    for folder in ("web", "app"):
        shutil.copytree(Path("/src") / folder, path / folder)
    common = path / "app/common.py"
    common.write_text(common.read_text().replace("3A.1", name))
    return path / "app/manager.py"


try:
    v1 = version("lab-v1")
    v2 = version("lab-v2")
    start("feed", Path("/src/app/feed.py"))
    start("manager", v1)
    wait(lambda: state()["version"] == "lab-v1")
    rid = post("watch/start")
    for action, code in [
        ("watch/start", 409),
        (rid + "/archive", 409),
        ("missing/start", 404),
        ("watch/order", 409),
    ]:
        response = requests.post(
            api + action, headers={"Origin": base, "X-Strategy": "local"}, timeout=5
        )
        assert response.status_code == code, response.text
    assert requests.post(api + rid + "/stop", timeout=5).status_code == 403
    wait(lambda: count() >= 6)
    unit = "strategy-" + rid
    services.append(unit)
    first = identity(rid)
    assert "ActiveState=active" in first
    assert (home / "state/runs" / rid / f"run_{rid}.py").read_text() == item(rid)[
        "source"
    ]
    assert any(x[1] == "收到首笔有效报价" for x in item(rid)["events"])
    n = count()
    run("systemctl", "restart", "lab3a-manager")
    wait(lambda: count() > n)
    assert identity(rid) == first
    n = count()
    run("systemctl", "stop", "lab3a-manager")
    time.sleep(4)
    with sqlite3.connect(home / "state/manager.sqlite") as db:
        raw = db.execute("SELECT snapshot FROM runs WHERE id=?", (rid,)).fetchone()[0]
        offline = json.loads(raw)["metrics"][1][1]
        assert offline > n
    start("upgrade", v2)
    wait(lambda: state()["version"] == "lab-v2")
    assert item(rid)["version"] == "lab-v1" and identity(rid) == first
    print("upgrade", first.replace("\n", " "), n, offline, flush=True)
    pause = home / "state/feed/pause"
    pause.touch()
    wait(lambda: item(rid).get("fault") == "行情过期")
    pause.unlink()
    wait(lambda: count() > offline)
    run("systemctl", "stop", "lab3a-feed")
    wait(lambda: item(rid).get("rpc") == False)
    start("feed2", Path("/src/app/feed.py"))
    wait(lambda: count() > offline and item(rid).get("rpc"), 55)
    assert identity(rid) == first
    print("stale, reconnect, same identity", count(), flush=True)
    sample = post("sample/start")
    error = post("fault/start")
    wait(lambda: item(error).get("result") == "脚本异常")
    wait(lambda: item(sample).get("result") == "自然结束")
    assert "模拟脚本异常" in item(error)["log"]
    assert item(sample)["version"] == "lab-v2"
    post(sample + "/archive")
    assert item(sample)["state"] == "已归档"
    post(sample + "/restore")
    assert item(sample)["state"] == "已停止"
    post(rid + "/stop")
    wait(lambda: item(rid).get("result") == "手动停止")
    crash = post("watch/start")
    assert item(rid)["result"] == "手动停止"
    wait(lambda: item(crash).get("metrics"))
    run("systemctl", "kill", "--signal=SIGKILL", "strategy-" + crash)
    wait(lambda: item(crash).get("result") == "进程意外退出")
    run("systemctl", "restart", "lab3a-upgrade")
    wait(lambda: item(crash).get("result") == "进程意外退出")
    time.sleep(10)
    stats = run("journalctl", "-u", "lab3a-feed2", "-o", "cat", "-n", "1", "--no-pager")
    assert json.loads(stats)[::2] == [0, 0] and json.loads(stats)[3] == 0, stats
    print("finished, failed, stopped, killed, restored; feed", stats)
except Exception:
    print(run("journalctl", "-n", "16", "--no-pager"))
    if (home / "state/manager.sqlite").exists():
        with sqlite3.connect(home / "state/manager.sqlite") as db:
            print(db.execute("SELECT strategy,outcome,snapshot FROM runs").fetchall())
            print(
                db.execute(
                    "SELECT text FROM records ORDER BY seq DESC LIMIT 4"
                ).fetchall()
            )
            services.extend(
                "strategy-" + r[0]
                for r in db.execute("SELECT id FROM runs WHERE ended IS NULL")
            )
    raise
finally:
    for unit in reversed(services):
        subprocess.run(
            ["systemctl", "stop", unit], capture_output=True, check=False, timeout=55
        )
    temp.cleanup()
