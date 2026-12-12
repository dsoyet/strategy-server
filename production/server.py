"""Single-user production Manager. No broker connection or strategy execution."""

import asyncio
import base64
import hashlib
import json
import os
import pprint
import secrets
import sqlite3
import subprocess
import tempfile
import time
from pathlib import Path

import httpx
import jwt
from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse

from production.admin import LIMIT, SYSTEMCTL, catalog, parse, unit, valid, validate

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
site = os.environ["SITE"]
origin = "https://" + site
issuer = os.environ["ISSUER"]
client = "strategy-" + site.split(".")[0]
base = "/strategy/"
callback_url = origin + base + "callback"
web = Path(__file__).resolve().parent.parent / "web"
config = Path("/etc/strategy")
state = Path("/run/strategy-views")
queue = Path("/run/strategy-control/inbox")
db = sqlite3.connect("manager.sqlite", isolation_level=None)
db.executescript("""
CREATE TABLE IF NOT EXISTS sessions(id TEXT PRIMARY KEY,expires INTEGER,kind TEXT,data TEXT);
CREATE TABLE IF NOT EXISTS archive(slot TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS checks(event TEXT PRIMARY KEY,at INTEGER);
""")


def check(event):
    db.execute("INSERT OR REPLACE INTO checks VALUES(?,unixepoch())", (event,))


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def cookie(response, kind, seconds, data=""):
    key = secrets.token_urlsafe(32)
    db.execute("DELETE FROM sessions WHERE expires<=unixepoch()")
    db.execute(
        "INSERT INTO sessions VALUES(?,unixepoch()+?,?,?)",
        (digest(key), seconds, kind, data),
    )
    response.set_cookie(
        kind,
        key,
        max_age=seconds,
        path=base,
        secure=True,
        httponly=True,
        samesite="lax",
    )
    return response


def session(req, kind="strategy_session"):
    key = digest(req.cookies.get(kind, ""))
    query = "SELECT data FROM sessions WHERE id=? AND kind=? AND expires>unixepoch()"
    if kind == "strategy_login":
        query = query.replace("SELECT data FROM", "DELETE FROM") + " RETURNING data"
    return db.execute(query, (key, kind)).fetchone()


@app.get(base)
async def home(request: Request):
    if not session(request):
        state, nonce, verifier = [secrets.token_urlsafe(40) for _ in range(3)]
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
            .decode()
            .rstrip("=")
        )
        url = httpx.URL(
            issuer + "/api/oidc/authorization",
            params=dict(
                client_id=client,
                scope="openid profile",
                redirect_uri=callback_url,
                response_type="code",
                state=state,
                nonce=nonce,
                code_challenge=challenge,
                code_challenge_method="S256",
            ),
        )
        return cookie(
            RedirectResponse(str(url), 303),
            "strategy_login",
            600,
            json.dumps([state, nonce, verifier]),
        )
    check("home")
    return HTMLResponse(
        (web / "index.html")
        .read_text()
        .replace(
            '<script src="scenarios.js"></script>',
            "<script>window.managed=window.production=true</script>",
        )
        .replace("模拟数据", "生产环境")
    )


@app.get(callback_url[len(origin) :])
async def callback(request: Request, code: str = "", state: str = ""):
    row = session(request, "strategy_login")
    if not row or not code:
        raise HTTPException(403)
    expected, nonce, verifier = json.loads(row[0])
    if state != expected:
        raise HTTPException(403)
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(32, connect=10), trust_env=False
        ) as http:
            token = (
                (
                    await http.post(
                        issuer + "/api/oidc/token",
                        data=dict(
                            client_id=client,
                            code=code,
                            code_verifier=verifier,
                            redirect_uri=callback_url,
                            grant_type="authorization_code",
                        ),
                    )
                )
                .raise_for_status()
                .json()["id_token"]
            )
            try:
                response = await http.get(issuer + "/jwks.json", timeout=8)
            except httpx.TransportError:
                response = await http.get(issuer + "/jwks.json")
            keys = response.raise_for_status().json()["keys"]
        key = next(
            k for k in keys if k["kid"] == jwt.get_unverified_header(token)["kid"]
        )
        claims = jwt.decode(
            token,
            jwt.PyJWK.from_dict(key).key,
            algorithms=["RS256"],
            issuer=issuer,
            audience=client,
            options={"require": ["exp", "iat", "sub", "nonce"]},
        )
        if (
            claims["nonce"] != nonce
            or claims.get("azp", client) != client
            or not claims["sub"]
        ):
            raise ValueError()
    except httpx.RequestError as error:
        print("OIDC unavailable", type(error).__name__, flush=True)
        return HTMLResponse(
            '<meta charset="utf-8">认证服务暂时不可用，<a href="./">重新登录</a>', 503
        )
    except (
        ValueError,
        jwt.PyJWTError,
        KeyError,
        TypeError,
        StopIteration,
        httpx.HTTPStatusError,
    ) as e:
        print("OIDC rejected", type(e).__name__, flush=True)
        raise HTTPException(403) from None
    # The issuer's owner-only two-factor policy selects the user.
    response = RedirectResponse(base, 303)
    response.delete_cookie(
        "strategy_login", path=base, secure=True, httponly=True, samesite="lax"
    )
    check("login")
    return cookie(response, "strategy_session", 28800)


@app.get(base + "{asset}")
async def static(asset: str, request: Request):
    if asset not in ("app.js", "style.css") or not session(request):
        raise HTTPException(403)
    return FileResponse(web / asset)


status_file = Path("/run/strategy-discovery/status.json")


def service_status():
    try:
        data = json.loads(status_file.read_bytes())
        if not isinstance(data["gateways"], dict):
            return {}
        # Three-minute catalog interval plus its service timeout and timer jitter.
        if not 0 <= time.time() - data["at"] < 240:
            return {"gateways": dict.fromkeys(data["gateways"], "UNKNOWN")}
        return data
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def snapshot():
    items = []
    entries = [p for p in sorted(config.iterdir()) if valid(p.name) and p.is_symlink()]
    statuses = {}
    if entries:
        rows = subprocess.check_output(
            [
                SYSTEMCTL,
                "show",
                "-p",
                "Id,ActiveState,InvocationID",
                *[unit(p.name) for p in entries],
            ],
            text=True,
            timeout=5,
        )
        for group in rows.strip().split("\n\n"):
            fields = dict(line.split("=", 1) for line in group.splitlines())
            statuses[fields["Id"]] = fields
    for entry in entries:
        slot = entry.name
        try:
            directory = entry.resolve(strict=True)
        except FileNotFoundError:
            continue
        manifest = json.loads((directory / "manifest.json").read_text())
        script = directory / "program.py"
        path = state / slot / "view.json"
        status = statuses[unit(slot)]
        alive = status["ActiveState"] in ("activating", "active", "deactivating")
        try:
            with os.fdopen(
                os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            ) as f:
                data = json.load(f)
        except FileNotFoundError:
            data = {}
        except (OSError, ValueError):
            data = {"fault": "快照读取失败"}
        if data.get("installation") != directory.name or (
            alive and data.get("run") != status.get("InvocationID")
        ):
            data = {}
        old = time.time() - data.get("heartbeat", 0) > 8
        if alive and old:
            data = dict(fault="等待进程心跳", rpc=False)
        archived = db.execute(
            "SELECT 1 FROM archive WHERE slot=?", (directory.name,)
        ).fetchone()
        result = data.get("result", "异常退出" if data else "")
        stage = (
            ("异常" if data.get("fault") else "运行中")
            if alive
            else ("已归档" if archived else "已停止")
        )
        mode = "只读"
        if "account" in manifest:
            mode = "策略交易" if "submit" in manifest["permissions"] else "只读"
        items.append(
            dict(
                data,
                id=slot,
                name=manifest["name"],
                installation=directory.name,
                strategyVersion=manifest["version"],
                requiresReview="account" in manifest,
                reviewEnabled=bool(os.environ.get("REGION")),
                kind="长期",
                age=mode + " · " + manifest["version"][:8],
                state=stage,
                alive=alive,
                health=data.get("fault") or "心跳正常",
                source=script.read_text(),
                metadata={k: v for k, v in manifest.items() if k != "version"},
                risk=[mode, "未查询", "未查询"],
                result=result,
                end="" if alive else data.get("updated", ""),
                log=data.get("log", ""),
            )
        )
    names = [item["name"] for item in items]
    for item in items:
        if names.count(item["name"]) > 1:
            item["name"] += " · " + item["id"]
    return dict(
        items=items,
        revision=os.environ["REVISION"][:12],
        version="生产环境",
        services=service_status(),
        gateway=os.environ["GATE"],
    )


@app.get(base + "api/status")
async def status(request: Request):
    if not session(request):
        raise HTTPException(401)
    check("api")
    return snapshot()


@app.get(base + "api/capabilities")
async def capabilities(request: Request):
    if not session(request):
        raise HTTPException(401)
    try:
        return catalog()
    except ValueError as exc:
        raise HTTPException(503, detail=str(exc))


@app.get(base + "api/source/{slot}")
async def edit(request: Request, slot: str):
    if not session(request):
        raise HTTPException(401)
    item = next((x for x in snapshot()["items"] if x["id"] == slot), None)
    if not item or item["state"] != "已停止":
        raise HTTPException(409, detail="请先停止策略")
    source = item["source"]
    import ast

    tree = ast.parse(source)
    if not any(
        isinstance(s, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == "STRATEGY" for t in s.targets)
        for s in tree.body
    ):
        source += (
            "\n\nSTRATEGY = "
            + pprint.pformat(item["metadata"], sort_dicts=False)
            + "\n"
        )
    return dict(source=source, installation=item["installation"])


@app.post(base + "api/source")
async def save(request: Request):
    if (
        request.headers.get("origin") != origin
        or request.headers.get("x-strategy") != "local"
        or not session(request)
    ):
        raise HTTPException(403)
    body = bytearray()
    async for part in request.stream():
        body.extend(part)
        if len(body) > LIMIT:
            raise HTTPException(413, detail="源码超过 128 KiB")
    slot = request.query_params.get("slot")
    previous = request.query_params.get("installation")
    if slot is None and previous is None:
        slot = "web_" + secrets.token_hex(7)
        # systemd DirectoryNotEmpty ignores filenames ending in .new
        previous = "create"
    elif not any(
        i["id"] == slot and i["installation"] == previous and i["state"] == "已停止"
        for i in snapshot()["items"]
    ):
        raise HTTPException(409, detail="运行状态或版本已变化，请重新打开")
    try:
        source = body.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
        info = parse(source, catalog())
        version = validate(info, source, info["gateway"])
    except SyntaxError as exc:
        raise HTTPException(422, detail=f"第 {exc.lineno} 行 · {exc.msg}")
    except (TypeError, RecursionError, ValueError, OverflowError) as exc:
        raise HTTPException(422, detail="请检查声明 · " + str(exc)[:120])
    request_path = queue / f"save.{slot}.{previous}"
    with tempfile.NamedTemporaryFile(dir=queue.parent / "stage", delete=False) as temp:
        temp.write(source.encode())
    try:
        # Single Manager, no await between the check and atomic publication.
        # IN_MOVED_TO wakes DirectoryNotEmpty even for an idle queue.
        if request_path.exists():
            raise HTTPException(409, detail="正在保存")
        os.rename(temp.name, request_path)
    finally:
        Path(temp.name).unlink(missing_ok=True)
    for _ in range(80):
        await asyncio.sleep(0.15)
        if not request_path.exists():
            data = snapshot()
            if any(
                i["id"] == slot
                and i["strategyVersion"] == version
                and i["installation"] != previous
                for i in data["items"]
            ):
                check("save")
                return dict(data, id=slot)
            raise HTTPException(409, detail="未保存，请检查运行状态及版本")
    raise HTTPException(503, detail="安装结果待核对，请检查列表")


@app.post(base + "api/{slot}/decision")
async def decision(request: Request, slot: str):
    if (
        request.headers.get("origin") != origin
        or request.headers.get("x-strategy") != "local"
        or not session(request)
    ):
        raise HTTPException(403)
    try:
        raw = await request.body()
        if len(raw) > 2048:
            raise ValueError()
        values = json.loads(raw)
        if not isinstance(values, dict) or set(values) != {
            "action",
            "minutes",
            "installation",
            "run",
            "reviewId",
            "version",
        }:
            raise ValueError()
        choice = values["action"]
        minutes = values["minutes"]
        if (
            choice not in ("approve", "deny", "revoke")
            or type(minutes) is not int
            or not (
                0 < minutes and minutes * 60 + time.time() < 2**63
                if choice == "approve"
                else minutes == 0
            )
        ):
            raise ValueError()
    except (TypeError, ValueError, OverflowError):
        raise HTTPException(422, detail="请检查授权期限和审核内容") from None
    item = next((i for i in snapshot()["items"] if i["id"] == slot), None)
    if not (
        item
        and item.get("requiresReview")
        and item.get("reviewEnabled")
        and item["alive"]
        and item.get("authorization")
        == ("已授权" if choice == "revoke" else "等待授权")
        and item.get("reviewId")
        and all(item.get(k) == values[k] for k in ("installation", "run", "reviewId"))
        and item["strategyVersion"] == values["version"]
    ):
        raise HTTPException(409, detail="运行实例或版本已变化，请重新核对")
    from production.channel import decide

    fields = dict(
        action=choice,
        run=item["run"],
        instance=slot,
        version=item["strategyVersion"],
        expected=item["reviewId"],
        resume=item["resuming"],
        expires=int(time.time()) + minutes * 60 if minutes else 0,
        session=digest("strategy-review:" + request.cookies["strategy_session"]),
    )
    try:
        await asyncio.to_thread(decide, fields)
    except PermissionError as exc:
        raise HTTPException(
            409, detail="交易服务拒绝本次操作 · " + str(exc)[:64]
        ) from None
    except (ValueError, OSError, KeyError):
        raise HTTPException(503, detail="交易服务未确认，请核对授权状态") from None
    return {"ok": True}


@app.post(base + "api/{slot}/{action}")
async def action(request: Request, slot: str, action: str):
    if (
        action not in ("start", "resume", "stop", "archive", "restore")
        or request.headers.get("origin") != origin
        or request.headers.get("x-strategy") != "local"
        or not session(request)
    ):
        raise HTTPException(403)
    item = next((i for i in snapshot()["items"] if i["id"] == slot), None)
    if not item:
        raise HTTPException(404)
    if action in ("archive", "restore"):
        if item["alive"] or not item["end"]:
            raise HTTPException(409)
        db.execute(
            "INSERT OR IGNORE INTO archive VALUES(?)"
            if action == "archive"
            else "DELETE FROM archive WHERE slot=?",
            (item["installation"],),
        )
    else:
        starting = action in ("start", "resume")
        if starting and item.get("requiresReview"):
            if not item.get("reviewEnabled"):
                raise HTTPException(403, detail="交易服务未接入")
            if request.query_params.get("installation") != item["installation"]:
                raise HTTPException(409, detail="版本已变化，请重新审核")
        if action == "resume" and (
            not item.get("hasState")
            or request.query_params.get("installation") != item["installation"]
        ):
            raise HTTPException(409, detail="没有与当前版本匹配的状态")
        if item["state"] == "已归档" or item["alive"] == starting:
            raise HTTPException(409)
        request_path = queue / f"{action}.{slot}.{item['installation']}"
        request_path.touch(exist_ok=True)
        for _ in range(100):
            await asyncio.sleep(0.2)
            if not request_path.exists():
                break
        if (
            next(
                (
                    i["alive"]
                    for i in snapshot()["items"]
                    if i["id"] == slot and i["installation"] == item["installation"]
                ),
                None,
            )
            != starting
        ):
            raise HTTPException(503, detail="进程状态未确认")
    return dict(snapshot(), id=slot)


@app.websocket(base + "ws")
async def ws(sock: WebSocket):
    if sock.headers.get("origin") != origin or not session(sock):
        return await sock.close()
    await sock.accept()
    try:
        previous = None
        while session(sock):
            data = snapshot()
            await sock.send_json(data)
            current = [(item["installation"], item["state"]) for item in data["items"]]
            if current != previous:
                check("ws")
                print(
                    "WS instances",
                    len(current),
                    "running",
                    sum(item["alive"] for item in data["items"]),
                    flush=True,
                )
                previous = current
            await asyncio.sleep(1)
        await sock.close(4401)
    except (WebSocketDisconnect, OSError):
        pass
