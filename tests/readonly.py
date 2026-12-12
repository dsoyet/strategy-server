"""Exercise production HTTP and WebSocket policy in an ephemeral local database."""

import os
import sqlite3
import sys
import time
from contextlib import chdir, closing
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
os.environ.update(
    SITE="test.invalid",
    ISSUER="https://issuer.invalid/auth",
    REVISION="test",
    GATE="TEST",
)
origin = "https://test.invalid"
base = "/strategy/"

with TemporaryDirectory() as directory, chdir(directory):
    from production import server

    # TestClient hosts ASGI on a separate thread from this test.
    server.db.close()
    server.db = sqlite3.connect(
        "manager.sqlite", isolation_level=None, check_same_thread=False
    )
    server.config = Path(directory)
    with (
        closing(server.db),
        TestClient(server.app, base_url=origin, follow_redirects=False) as client,
    ):
        assert client.get(base + "api/status").status_code == 401
        r = client.get(base)
        assert r.status_code == 303
        query = parse_qs(urlsplit(r.headers["location"]).query)
        assert query["redirect_uri"] == [origin + base + "callback"]
        assert query["code_challenge_method"] == ["S256"]
        assert all(
            k in r.headers["set-cookie"]
            for k in ("HttpOnly", "Secure", "Path=/strategy/", "SameSite=lax")
        )
        assert client.get(base + "callback?code=invalid&state=other").status_code == 403
        assert (
            client.get(
                base + "callback",
                params={"code": "invalid", "state": query["state"][0]},
            ).status_code
            == 403
        )
        # Local fixture only. No network, broker, or production session.
        key = os.urandom(32).hex()
        server.db.execute(
            "INSERT INTO sessions VALUES(?,?,?,?)",
            (server.digest(key), time.time() + 60, "strategy_session", ""),
        )
        client.cookies.set("strategy_session", key, path=base)
        import json

        from production import admin

        server.status_file = Path(directory) / "status.json"
        assert server.snapshot()["services"] == {}
        health = dict(
            at=time.time(), rpc=True, gateways={"TEST": "READY"}, execution=True
        )
        server.status_file.write_text(json.dumps(health))
        assert client.get(base + "api/status").json()["services"] == health
        server.status_file.write_text(json.dumps(dict(health, at=time.time() - 300)))
        assert server.snapshot()["services"] == {"gateways": {"TEST": "UNKNOWN"}}
        server.status_file.write_text(json.dumps(health))
        admin.CATALOG = Path(directory) / "catalog"
        admin.CATALOG.write_text(
            json.dumps(dict(at=time.time(), gateway="TEST", symbols=["A.LOCAL"]))
        )
        assert client.get(base + "api/capabilities").json()["symbols"] == ["A.LOCAL"]
        src = "STRATEGY=dict()\ndef run(engine): pass"
        headers = {"Origin": origin, "X-Strategy": "local"}
        assert client.post(base + "api/source", content=src).status_code == 403
        good = 'STRATEGY={"name":"Test","gateway":"TEST","symbol":"A.LOCAL","permissions":["market.read"]}\nraise AssertionError()\ndef run(engine): pass'
        assert admin.parse(good, admin.catalog())["name"] == "Test"
        for bad in [
            src,
            good + "!",
            good.replace("TEST", "OTHER"),
            good.replace("A.LOCAL", "B.LOCAL"),
            good.replace("market.read", "submit"),
            good.replace('"Test"', "str(3)"),
        ]:
            assert (
                client.post(
                    base + "api/source", content=bad, headers=headers
                ).status_code
                == 422
            )
        assert (
            client.post(
                base + "api/source?slot=a&installation=old",
                content=good,
                headers=headers,
            ).status_code
            == 409
        )
        from types import SimpleNamespace
        from unittest.mock import patch

        server.queue = Path(directory) / "inbox"
        server.queue.mkdir()
        (Path(directory) / "stage").mkdir()
        rows = []

        async def installed(delay):
            (job,) = server.queue.iterdir()
            action, slot, suffix = job.name.split(".")
            assert action == "save" and suffix == "create" and job.read_text() == good
            version = admin.validate(admin.parse(good, admin.catalog()), good, "TEST")
            rows.append(
                dict(
                    id=slot,
                    installation="version1",
                    strategyVersion=version,
                    state="运行中",
                )
            )
            job.unlink()

        with (
            patch.object(server, "snapshot", lambda: dict(items=rows)),
            patch.object(server, "asyncio", SimpleNamespace(sleep=installed)),
        ):
            response = client.post(base + "api/source", content=good, headers=headers)
            assert response.status_code == 200
            slot = response.json()["id"]
            assert (
                client.post(
                    base + f"api/source?slot={slot}&installation=version1",
                    content=good,
                    headers=headers,
                ).status_code
                == 409
            )
            assert client.get(base + "api/source/" + slot).status_code == 409
            rows[0].update(alive=False, state="已停止")
            url = base + f"api/{slot}/resume?installation="
            assert client.post(url + "version1", headers=headers).status_code == 409
            rows[0]["hasState"] = True
            assert client.post(url + "old", headers=headers).status_code == 409

            async def resumed(delay):
                job = server.queue / f"resume.{slot}.version1"
                job.unlink()
                rows[0]["alive"] = True

            server.asyncio.sleep = resumed
            assert client.post(url + "version1", headers=headers).status_code == 200
            server.asyncio.sleep = installed
            admin.CATALOG.write_text(
                json.dumps(
                    dict(
                        at=time.time(),
                        gateway="TEST",
                        symbols=["A.LOCAL"],
                        state="READY",
                        declaration=dict(
                            account="LAB", types=["LIMIT"], sides=["LONG:OPEN"]
                        ),
                    )
                )
            )
            info = dict(
                name="draft",
                gateway="TEST",
                symbol="A.LOCAL",
                permissions=["market.read", "submit"],
                account="LAB",
                rules={
                    "A.LOCAL": dict(
                        types=["LIMIT"],
                        sides=["LONG:OPEN"],
                        max_volume="1",
                        max_total_volume="2",
                        limit_range=["1", "2"],
                    )
                },
            )
            good = (
                "STRATEGY="
                + repr(info)
                + "\nraise AssertionError()\ndef run(engine): pass"
            )
            saved = client.post(base + "api/source", content=good, headers=headers)
            assert saved.status_code == 200, saved.text
            rows[-1].update(
                alive=False, state="已停止", requiresReview=True, reviewEnabled=False
            )
            assert (
                client.post(
                    base + "api/" + saved.json()["id"] + "/start", headers=headers
                ).status_code
                == 403
            )
            assert not list(server.queue.iterdir())
        assert "scenarios.js" not in client.get(base).text
        assert client.get(base + "app.js").status_code == 200
        assert client.get(base + "style.css").status_code == 200
        assert client.get(base + "scenarios.js").status_code == 403
        assert client.get(base + "api/status").json()["items"] == []
        for action in ("submit", "modify", "cancel", "grant", "revoke", "review"):
            assert (
                client.post(
                    base + "api/a/" + action,
                    headers={"Origin": origin, "X-Strategy": "local"},
                ).status_code
                == 403
            )
        assert (
            client.post(
                base + "api/a/start", headers={"Origin": origin, "X-Strategy": "local"}
            ).status_code
            == 404
        )
        assert (
            client.post(
                base + "api/a/start",
                headers={"Origin": "https://invalid.invalid", "X-Strategy": "local"},
            ).status_code
            == 403
        )
        try:
            with client.websocket_connect(
                base + "ws", headers={"Origin": "https://invalid.invalid"}
            ):
                raise AssertionError("cross-origin socket")
        except WebSocketDisconnect:
            pass
        with client.websocket_connect(base + "ws", headers={"Origin": origin}) as ws:
            data = ws.receive_json()
            assert data["items"] == [] and data["services"] == health
            server.db.execute("DELETE FROM sessions")
            assert ws.receive()["code"] == 4401
        assert client.get(base + "api/status").status_code == 401
    server.db.close()

print("production policy passed")
