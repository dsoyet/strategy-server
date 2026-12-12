"""Loopback Chrome, real redirects and reviewer ASGI. Synthetic provider and Manager state."""

from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
import json
from pathlib import Path
import ssl
from threading import Thread
from urllib.parse import urlsplit, parse_qs
from playwright.sync_api import sync_playwright, expect


def browser_flow(reviewer, client):
    web = Path(__file__).resolve().parents[1] / "web"
    base = "https://manager.invalid/strategy/"
    html = (
        (web / "index.html")
        .read_text(encoding="utf8")
        .replace(
            '<script src="scenarios.js"></script>',
            "<script>window.managed=window.production=true</script>",
        )
    )
    item = dict(
        id="case",
        name="实验",
        kind="长期",
        age="未授权",
        state="已停止",
        alive=False,
        risk=["未授权", "未查询", "未查询"],
        source="",
        log="",
        installation="v1",
        requiresReview=True,
        approval=reviewer.origin,
    )
    responses = []
    reviewer.failure = False
    reviewer.changes = {}

    class Site(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, status, body=b"", **headers):
            self.send_response(status)
            for k, v in headers.items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            url = "https://" + self.headers["Host"] + self.path
            if url == base:
                return self.reply(
                    200, html.encode(), **{"Content-Type": "text/html;charset=utf-8"}
                )
            if url in [base + "app.js", base + "style.css"]:
                return self.reply(
                    200,
                    (web / url.split("/")[-1]).read_bytes(),
                    **{
                        "Content-Type": "text/css"
                        if url.endswith("css")
                        else "text/javascript"
                    },
                )
            if url == base + "api/status":
                return self.reply(200, json.dumps(dict(items=[item])).encode())
            if (
                url == base + "api/case/start?installation=v1"
                and self.command == "POST"
            ):
                item.update(
                    alive=True, state="运行中", run=client.run, authorization="等待授权"
                )
                return self.reply(
                    200, json.dumps(dict(items=[item], id="case")).encode()
                )
            if url.startswith(reviewer.issuer + "/api/oidc/authorization?"):
                reviewer.query = parse_qs(urlsplit(url).query)
                return self.reply(
                    303,
                    Location=reviewer.origin
                    + "/callback?code=local&state="
                    + reviewer.query["state"][0],
                )
            if url.startswith(reviewer.origin + "/"):
                reviewer.web.cookies.clear()
                response = reviewer.web.request(
                    self.command,
                    url,
                    headers=dict(self.headers),
                    content=self.rfile.read(int(self.headers.get("Content-Length", 0))),
                )
                if self.command == "POST":
                    responses.append(response.status_code)
                    if response.status_code == 200 and len(responses) == 1:
                        item.update(
                            authorization="已授权",
                            until=client.call("check")["expires"],
                        )
                    else:
                        item.update(alive=False, state="已停止", authorization="已撤销")
                return self.reply(
                    response.status_code, response.content, **dict(response.headers)
                )
            self.reply(404)

        do_POST = do_GET

    with ThreadingHTTPServer(("127.0.0.1", 0), Site) as server, sync_playwright() as pw:
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain("localhost.crt", "localhost.key")
        server.socket = tls.wrap_socket(server.socket, server_side=True)
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            browser = pw.chromium.launch(
                channel="chrome",
                args=[
                    "--no-proxy-server",
                    f"--host-resolver-rules=MAP *.invalid 127.0.0.1:{server.server_port}",
                ],
            )
            page = browser.new_page(ignore_https_errors=True)
            page.set_default_timeout(6000)
            page.route_web_socket(
                "**/*", lambda s: s.send(json.dumps(dict(items=[item])))
            )
            page.goto(base + "#case")
            page.get_by_text("审核并运行", exact=True).click()
            expect(page.locator("body")).to_contain_text(client.review["version"])
            page.locator("input[name=minutes]").fill("15")
            page.get_by_text("授权并运行", exact=True).click()
            expect(page.locator("main")).to_contain_text("剩余")
            page.get_by_text("撤销授权", exact=True).click()
            page.locator("form").get_by_text("撤销授权", exact=True).click()
            expect(page.locator("main")).to_contain_text("已撤销")
            assert responses == [200, 200]
            browser.close()
            print("Chrome approval, return, countdown and revocation passed")
        finally:
            server.shutdown()
