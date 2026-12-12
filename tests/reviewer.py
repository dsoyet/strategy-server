"""Isolated OIDC provider, real signatures, independent Trading Server app."""

import base64
from hashlib import sha256
import re
from time import time
from urllib.parse import parse_qs, urlsplit
import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from trading_server.strategy_approval import create


class Reviewer:
    def __init__(self, engine):
        self.origin = "https://approval.invalid"
        self.issuer = "https://issuer.invalid"
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.jwk = jwt.algorithms.RSAAlgorithm.to_jwk(
            self.key.public_key(), as_dict=True
        ) | {"kid": "key", "alg": "RS256"}
        self.app = create(
            engine,
            self.issuer,
            self.origin,
            "reviewer",
            "https://manager.invalid/strategy/",
            httpx.MockTransport(self.provider),
        )
        self.web = TestClient(self.app, base_url=self.origin, follow_redirects=False)

    def provider(self, request):
        if request.url.path == "/jwks.json":
            return httpx.Response(200, json={"keys": [self.jwk]})
        assert request.url.path == "/api/oidc/token"
        if self.failure:
            raise httpx.ConnectError("offline")
        form = parse_qs(request.content.decode())
        assert (
            base64.urlsafe_b64encode(sha256(form["code_verifier"][0].encode()).digest())
            .decode()
            .rstrip("=")
            == self.query["code_challenge"][0]
        )
        now = int(time())
        claims = (
            dict(
                sub="owner",
                aud="reviewer",
                iss=self.issuer,
                iat=now,
                auth_time=now,
                amr=["pwd", "otp"],
                exp=now + 120,
                nonce=self.query["nonce"][0],
            )
            | self.changes
        )
        return httpx.Response(
            200,
            json={
                "id_token": jwt.encode(
                    claims, self.key, algorithm="RS256", headers={"kid": "key"}
                )
            },
        )

    def open(self, client, failure=False, **changes):
        self.failure = failure
        self.changes = changes
        response = self.web.get("/review/" + client.run)
        assert response.status_code == 303
        self.query = parse_qs(urlsplit(response.headers["location"]).query)
        page = self.web.get(
            "/callback", params={"code": "local", "state": self.query["state"][0]}
        )
        if changes or failure:
            assert page.status_code == 403
            return
        assert page.status_code == 200, page.text
        assert client.review["version"] in page.text and client.run in page.text
        self.csrf = re.search('name="csrf" value="([^"]+)"', page.text)[1]

    def send(self, action, minutes="25", origin=None):
        return self.web.post(
            "/decision",
            data={"csrf": self.csrf, "action": action, "minutes": minutes},
            headers={"Origin": origin or self.origin},
        ).status_code
