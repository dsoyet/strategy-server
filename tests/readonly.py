"""Exercise production HTTP and WebSocket policy in an ephemeral local database."""

import os
import sys
import sqlite3
from contextlib import chdir, closing
import time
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
            assert ws.receive_json()["items"] == []
            server.db.execute("DELETE FROM sessions")
            assert ws.receive()["code"] == 4401
        assert client.get(base + "api/status").status_code == 401
    server.db.close()

print("production policy passed")
