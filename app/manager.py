import asyncio
import json
import os
import secrets
import sqlite3
import subprocess
import threading
from contextlib import asynccontextmanager
from time import time
from uuid import uuid4

from common import ROOT, VERSION  # isort: split

import processes
import store
import uvicorn
from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware


async def monitor():
    while True:
        try:
            await asyncio.to_thread(processes.reconcile)
            app.state.error = None
        except Exception as exc:  # noqa: BLE001 — preserve monitoring on transient OS failures
            app.state.error = str(exc)
        await asyncio.sleep(1)


@asynccontextmanager
async def lifespan(app):
    store.init()
    app.state.error = None
    task = asyncio.create_task(monitor())
    try:
        yield
    finally:
        task.cancel()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
web = ROOT / "web"
review_lock = threading.Lock()
ticket = None


@app.post("/paper/{action}")
def paper_command(action: str, request: Request, run: str = ""):
    global ticket
    from authorization import browser_key, control, review, send

    if (
        not os.getenv("PAPER_CONTROL")
        or request.headers.get("origin") != "http://" + request.headers["host"]
        or not secrets.compare_digest(request.headers.get("x-paper", ""), browser_key())
    ):
        raise HTTPException(403, "请从本地模拟启动器进入授权会话")
    if action == "revoke":
        with store.db() as c:
            if not c.execute(
                "SELECT 1 FROM runs WHERE id=? AND strategy='paper'", (run,)
            ).fetchone():
                raise HTTPException(404)
        result = send(control(), {"action": "revoke", "run": run})
        if result != "REVOKED":
            raise HTTPException(409, "撤销尚未确认，请停止策略并核对")
        with store.db(True) as c:
            store.record(c, run, "已主动撤销授权")
        return snapshot()
    with review_lock:
        if action == "review":
            ticket = {**review(), "run": uuid4().hex, "expires": time() + 120}
            return ticket
        if action != "approve" or not ticket or ticket["run"] != run:
            raise HTTPException(409, "授权请求已失效")
        approved, ticket = ticket, None
    if (
        approved["expires"] < time()
        or approved["spec"] != review()["spec"]
        or app.state.error
    ):
        raise HTTPException(409, "环境或权限已变化，请重新审核")
    try:
        with store.db(True) as c:
            store.reserve(c, "paper", approved)
    except sqlite3.IntegrityError:
        raise HTTPException(409, "已有运行实例") from None
    try:
        result = send(
            control(), {"action": "approve", "run": run, "spec": approved["spec"]}
        )
        if result != "APPROVED":
            store.finish(run, "startup_failed", result)
            raise HTTPException(409, "模拟授权未通过 · " + result)
        with store.db(True) as c:
            store.record(c, run, "本次模拟交易已授权")
        processes.launch(run, paper=True)
    except (OSError, sqlite3.Error, subprocess.SubprocessError) as exc:
        store.finish(run, "startup_failed", str(exc))
        raise HTTPException(503, "模拟环境未就绪") from exc
    return dict(id=run, **snapshot())


def snapshot():
    return {"version": VERSION, "items": store.project(), "error": app.state.error}


@app.get("/api/state")
def state():
    return snapshot()


@app.websocket("/ws")
async def updates(ws: WebSocket):
    if ws.headers.get("origin") != "http://" + ws.headers["host"]:
        await ws.close(code=1008)
        return
    await ws.accept()
    prev = None
    try:
        while True:
            payload = json.dumps(await asyncio.to_thread(snapshot), ensure_ascii=False)
            if payload != prev:
                await ws.send_text(payload)
                prev = payload
            try:
                if (await asyncio.wait_for(ws.receive(), 0.5))[
                    "type"
                ] == "websocket.disconnect":
                    return
            except TimeoutError:
                pass
    except WebSocketDisconnect:
        return


@app.post("/api/{sid}/{action}")
def command(sid: str, action: str, request: Request, value: int | None = None):
    if (
        request.headers.get("origin") != "http://" + request.headers["host"]
        or request.headers.get("x-strategy") != "local"
    ):
        raise HTTPException(403)
    with store.db(True) as c:
        row = c.execute("SELECT * FROM runs WHERE id=?", (sid,)).fetchone()
        key = row["strategy"] if row else sid
        if key not in store.CATALOG:
            raise HTTPException(404)
        if action == "restore" and row and row["archived"]:
            c.execute("UPDATE runs SET archived=0 WHERE id=?", (sid,))
            store.record(c, sid, "恢复归档，保持停止")
        elif row and row["archived"]:
            raise HTTPException(409, "已归档")
        elif action == "archive" and row and row["ended"]:
            c.execute("UPDATE runs SET archived=1 WHERE id=?", (sid,))
            store.record(c, sid, "归档")
        elif action == "stop" and row and not row["ended"]:
            c.execute("UPDATE runs SET stop=coalesce(stop,?) WHERE id=?", (time(), sid))
            store.record(c, sid, "请求停止")
        elif (
            action == "param"
            and store.CATALOG[key][2]
            and value
            and 1 <= value <= 2147483647
        ):
            c.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (key, value))
        elif action == "start" and (not row or row["ended"]):
            if key == "paper":
                raise HTTPException(403, "新运行实例需要独立授权")
            if app.state.error:
                raise HTTPException(409, "等待进程状态核对")
            try:
                sid = store.reserve(c, key)
            except sqlite3.IntegrityError:
                raise HTTPException(409, "该策略已启动") from None
        else:
            raise HTTPException(409, "操作不适用于当前状态")
    if action == "start":
        try:
            processes.launch(sid)
        except (OSError, subprocess.SubprocessError) as exc:
            with store.db(True) as c:
                store.record(c, sid, str(exc), "log")
            raise HTTPException(503, "启动未确认，请查看策略状态") from exc
    return dict(id=sid, **snapshot())


@app.get("/")
@app.get("/index.html")
def index():
    return HTMLResponse(
        (web / "index.html")
        .read_text(encoding="utf-8")
        .replace(
            '<script src="scenarios.js"></script>',
            "<script>window.managed=true</script>",
        ),
        headers={"Cache-Control": "no-store"},
    )


app.mount("/", StaticFiles(directory=web))
if __name__ == "__main__":
    uvicorn.run(
        app,
        host="127.0.0.1",
        port=8767 if os.getenv("PAPER_CONTROL") else 8766,
        access_log=False,
    )
