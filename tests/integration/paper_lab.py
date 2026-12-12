"""Isolated desktop acceptance. The managed paper service alone uses port 8767."""

import json
import os
import secrets
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.request import urlopen

from playwright.sync_api import expect, sync_playwright

root = Path(__file__).resolve().parents[2]
python = root.parent / "trading-server/.venv/Scripts/python.exe"
sys.path[:0] = [
    str(root / "app"),
    str(root / ".venv/api"),
    str(root.parent / "trading-server/src"),
]
import psutil
from trading_server.strategy_sim import sign

url = "http://127.0.0.1:8767"
with socket.socket() as sock:
    sock.bind(("127.0.0.1", 8767))
key = secrets.token_hex(32)
jobs = []


def start(name):
    p = subprocess.Popen(
        [python, "-B", home / f"app/{name}.py"],
        cwd=root,
        env={
            **os.environ,
            "STRATEGY_HOME": str(home),
            "PYTHONUTF8": "1",
            "PAPER_CONTROL": key,
            "PYTHONPATH": os.pathsep.join(
                str(p)
                for p in (
                    root / ".venv/api",
                    root / ".venv/script",
                    root.parent / "trading-server/src",
                )
            ),
        },
        stdout=subprocess.DEVNULL,
    )
    jobs.append(p)
    return p


def wait(fn, seconds=22):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            if fn():
                return
        except (OSError, sqlite3.OperationalError):
            pass
        time.sleep(0.15)
    raise TimeoutError(fn.__code__.co_firstlineno)


def state():
    with urlopen(url + "/api/state", timeout=3) as r:
        return json.load(r)["items"]


def sql(query):
    c = sqlite3.connect(home / "paper.sqlite")
    try:
        return c.execute(query).fetchall()
    finally:
        c.close()


def kill(p):
    p.kill()
    p.wait(10)


def check_oms():
    # Only the random loopback sockets created under this test's temporary home.
    script = """
import sys,json
from pathlib import Path
sys.path.insert(0,str(Path('..','trading-server','src').resolve()))
from trading_server.bootstrap import prepare
home=Path(sys.argv[1])
prepare(home/'check')
from vnpy.rpc import RpcClient
rpc=json.loads((home/'mock.json').read_text())
assert all(addr.startswith('tcp://127.0.0.1:') for addr in rpc.values())
client=RpcClient()
client.callback=lambda *args: None
client.subscribe_topic('')
client.start(rpc['rep'],rpc['pub'])
try:
    snap=client.get_gateway_snapshot('SIM_A',timeout=3000)
    assert len(snap['orders'])==3 and len(snap['trades'])==1
    assert len(snap['positions'])==1 and snap['positions'][0].volume==1
    assert len(snap['active_orders'])==1
finally:
    client.wake_clients(timeout=2000)
    client.stop()
    client.join()
"""
    subprocess.run(
        [python, "-B", "-c", script, str(home)], cwd=root, check=True, timeout=14
    )


with tempfile.TemporaryDirectory() as tmp, sync_playwright() as api:
    home = Path(tmp)
    for folder in ("app", "web"):
        shutil.copytree(root / folder, home / folder)
    chrome = api.chromium.launch(channel="chrome")
    page = chrome.new_page(viewport={"width": 390, "height": 860})
    page.set_default_timeout(6000)
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    manager = start("manager")
    feed = start("feed")

    def click(text):
        page.get_by_text(text, exact=True).first.click()

    try:
        wait(state)
        wait(lambda: sql("SELECT count(*) FROM grants"))
        time.sleep(2)
        headers = {"Origin": url, "X-Strategy": "local"}
        for path in ("/api/paper/start", "/paper/review", "/paper/approve"):
            assert page.request.post(url + path, headers=headers).status == 403
        page.goto(
            url + "/#session=" + sign(bytes.fromhex(key), ["browser", "paper-v1"])
        )
        click("审核并启动")
        click("审核源码与依赖")
        expect(page.locator("dialog pre")).to_contain_text("def run")
        assert page.locator("dialog").evaluate("e=>e.scrollWidth<=e.clientWidth")
        click("取消")
        assert sql("SELECT count(*) FROM grants") == [(0,)]
        click("审核并启动")
        expect(page.locator("dialog")).to_be_visible()
        declaration = home / "app/paper.json"
        previous = declaration.read_bytes()
        declaration.write_text(json.dumps(json.loads(previous) | {"max_qty": 2}))
        click("授权并启动")
        expect(page.locator("body")).to_contain_text("请重新审核")
        assert sql("SELECT count(*) FROM grants") == [(0,)]
        declaration.write_bytes(previous)
        click("审核并启动")
        click("授权并启动")
        wait(lambda: len(sql("SELECT oid FROM orders")) >= 1)
        kill(manager)
        wait(lambda: len(sql("SELECT oid FROM orders")) == 3)
        assert sql("SELECT state FROM orders ORDER BY placed") == [
            ("FILLED",),
            ("CANCELLED",),
            ("OPEN",),
        ]
        manager = start("manager")
        wait(state)
        expect(page.locator(".risk")).to_contain_text("1 笔", timeout=14000)
        before = sql("SELECT oid,state,fill FROM orders ORDER BY placed")
        kill(feed)
        feed = start("feed")
        wait(lambda: sql("SELECT count(*) FROM inbox WHERE result IS NULL") == [(0,)])
        time.sleep(6)
        assert feed.poll() is None and before == sql(
            "SELECT oid,state,fill FROM orders ORDER BY placed"
        )
        assert sql("SELECT status FROM grants") == [("ACTIVE",)]
        check_oms()
        click("撤销授权")
        wait(lambda: sql("SELECT status FROM grants") == [("REVOKED",)])
        expect(page.locator(".meta .badge")).to_have_text("已停止", timeout=45000)
        expect(page.locator(".risk")).to_contain_text("多 1 手")
        expect(page.locator(".risk")).to_contain_text("1 笔")
        click("审核并启动")
        click("授权并启动")
        wait(lambda: len(sql("SELECT oid FROM orders")) == 6)
        click("停止策略")
        expect(page.locator(".meta .badge")).to_have_text("已停止", timeout=18000)
        expect(page.locator(".risk")).to_contain_text("模拟多 2 手")
        expect(page.locator(".risk")).to_contain_text("1 笔")
        assert len(sql("SELECT DISTINCT run FROM grants")) == 2
        click("审核并启动")
        click("授权并启动")
        wait(lambda: len(sql("SELECT oid FROM orders")) >= 7)
        latest = next(s for s in state() if s.get("paper") and s.get("alive"))
        c = sqlite3.connect(home / "manager.sqlite")
        pid = c.execute("SELECT pid FROM runs WHERE id=?", (latest["id"],)).fetchone()[
            0
        ]
        c.close()
        process = psutil.Process(pid)
        assert process.cmdline()[-1] == latest["id"]
        process.kill()
        process.wait(8)
        wait(lambda: any(s.get("result") == "进程意外退出" for s in state()))
        at_exit = sql("SELECT oid,state FROM orders ORDER BY placed")
        kill(manager)
        manager = start("manager")
        wait(state)
        time.sleep(3)
        assert sql("SELECT oid,state FROM orders ORDER BY placed") == at_exit
        assert len(sql("SELECT DISTINCT run FROM grants")) == 3
        assert not any(s.get("alive") for s in state())
        click("审核并启动")
        click("授权并启动")
        wait(lambda: len(sql("SELECT oid FROM orders")) > len(at_exit))
        source = home / "app/paper.py"
        source.write_bytes(source.read_bytes() + b"\n# changed after approval\n")
        wait(
            lambda: (
                sql("SELECT status FROM grants ORDER BY rowid DESC LIMIT 1")
                == [("INSTANCE_CHANGED",)]
            )
        )
        wait(lambda: not any(s.get("alive") for s in state()))
        page.goto(url + "/#watch")
        click("启动策略")
        expect(page.locator(".plot")).to_be_visible(timeout=20000)
        click("停止策略")
        expect(page.locator(".meta .badge")).to_have_text("已停止", timeout=15000)
        assert len(sql("SELECT run FROM grants")) == 4
        assert not errors, errors
        print(
            "PASS browser consent, cancellation, manager downtime, Trading Server restart, revoke, independent reapproval, stop, residual position and order"
        )
    except Exception:
        print("browser", page.locator("body").inner_text()[:550], errors)
        if (home / "paper.sqlite").exists():
            print("audit", sql("SELECT result FROM audit ORDER BY seq DESC LIMIT 10"))
        try:
            print(
                [
                    (s["name"], s["state"], s["log"][-500:])
                    for s in state()
                    if s["key"] == "paper"
                ]
            )
        except OSError:
            pass
        raise
    finally:
        chrome.close()
        for job in jobs:
            if job.poll() is None:
                kill(job)
        if (home / "manager.sqlite").exists():
            c = sqlite3.connect(home / "manager.sqlite")
            for rid, pid in c.execute(
                "SELECT id,pid FROM runs WHERE ended IS NULL AND pid IS NOT NULL"
            ):
                try:
                    p = psutil.Process(pid)
                    if p.cmdline()[-1:] == [rid]:
                        p.terminate()
                        p.wait(8)
                except psutil.NoSuchProcess:
                    pass
            c.close()
