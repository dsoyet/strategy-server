"""Windows desktop acceptance with independent local sandbox processes."""

import json
import os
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
sys.path.insert(0, str(root / ".venv/api"))
import psutil

url = "http://127.0.0.1:8766"
with socket.socket() as sock:
    sock.bind(("127.0.0.1", 8766))


def wait(fn):
    end = time.monotonic() + 25
    while time.monotonic() < end:
        try:
            if fn():
                return
        except OSError:
            pass
        time.sleep(0.2)
    raise TimeoutError(fn.__code__.co_firstlineno)


def start(name):
    return subprocess.Popen(
        [python, "-B", root / f"app/{name}.py"],
        cwd=root,
        env={**os.environ, "STRATEGY_HOME": str(home), "PYTHONUTF8": "1"},
        stdout=subprocess.DEVNULL,
    )


def items():
    with urlopen(url + "/api/state", timeout=2) as res:
        return json.load(res)["items"]


with tempfile.TemporaryDirectory() as tmp, sync_playwright() as api:
    home = Path(tmp)
    feed = start("feed")
    manager = start("manager")
    chrome = api.chromium.launch(channel="chrome")
    page = chrome.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))

    def click(text):
        page.get_by_text(text, exact=True).first.click(timeout=6000)

    try:
        wait(lambda: items())
        page.goto(url)
        click("模拟价格跟踪")
        click("启动策略")
        expect(page.locator(".plot")).to_be_visible(timeout=20000)
        rid = page.url.split("#")[-1]
        initial = page.locator(".numbers strong").nth(1).inner_text()
        click("运行日志")
        expect(page.locator("details[open]")).to_contain_text("续期", timeout=13000)
        manager.kill()
        manager.wait(timeout=8)
        expect(page.locator(".demo")).to_contain_text("连接中断")
        manager = start("manager")
        expect(page.locator(".demo")).to_have_text("模拟数据", timeout=14000)
        assert page.url.endswith(rid)
        assert int(page.locator(".numbers strong").nth(1).inner_text()) > int(initial)
        click("停止策略")
        expect(page.locator(".meta .badge")).to_have_text("已停止", timeout=15000)
        click("归档")
        expect(page.locator(".meta .badge")).to_have_text("已归档")
        click("恢复归档")
        expect(page.locator(".meta .badge")).to_have_text("已停止")
        click("交易策略")
        click("行情采样")
        click("策略参数")
        page.locator("input").fill("3")
        click("保存")
        expect(page.locator("details p")).to_contain_text("本次参数 3")
        click("启动策略")
        expect(page.locator(".panel .message")).to_contain_text(
            "自然结束", timeout=21000
        )
        assert page.locator(".numbers strong").nth(1).inner_text() == "3"
        page.set_viewport_size({"width": 390, "height": 850})
        click("系统状态")
        expect(page.locator("table")).to_contain_text("SIM_A")
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        assert not errors, errors
        print(
            "PASS WebSocket, manager kill/reconnect, stop, archive/restore, parameter, natural exit, mobile"
        )
    finally:
        chrome.close()
        manager.terminate()
        manager.wait(timeout=8)
        if (home / "manager.sqlite").exists():
            db = sqlite3.connect(home / "manager.sqlite")
            for rid, pid in db.execute(
                "SELECT id,pid FROM runs WHERE ended IS NULL AND pid IS NOT NULL"
            ):
                try:
                    p = psutil.Process(pid)
                    if p.cmdline()[-1:] == [rid]:
                        p.terminate()
                        p.wait(5)
                except psutil.NoSuchProcess:
                    pass
            db.close()
        feed.terminate()
        feed.wait(timeout=8)
