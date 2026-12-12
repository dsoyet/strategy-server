"""Run the isolated lab, then replay its SQLite projections in the accepted UI."""

import json
import os
import subprocess
import sys
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

root = Path(__file__).resolve().parents[1]
python = (
    root.parent
    / "trading-server/.venv"
    / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
)
result = subprocess.run(
    [str(python), "-B", "lab/verify.py", "--views"],
    cwd=root,
    capture_output=True,
    check=False,
    timeout=120,
    encoding="utf-8",
    env={**os.environ, "PYTHONUTF8": "1"},
)
if result.returncode:
    sys.exit(result.stdout[-1000:] + result.stderr[-2500:])
lines = result.stdout.splitlines()
views = json.loads(next(s[6:] for s in lines if s.startswith("VIEWS=")))
for line in lines:
    if line.startswith(("official:", "routed:", "SQLite replay:", "generation:")):
        print(line)

with sync_playwright() as api:
    browser = api.chromium.launch(channel="chrome")
    page = browser.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))

    # Supply only the mock data, never replace any UI component or handler.
    def serve(route):
        name = route.request.url.split("/")[-1]
        if name == "scenarios.js":
            route.fulfill(
                content_type="text/javascript",
                body="const strategies=" + json.dumps(views),
            )
        elif name in {"index.html", "app.js", "style.css"}:
            route.fulfill(path=root / "web" / name)
        else:
            route.abort()

    page.route("**/*", serve)
    page.goto("http://localhost/index.html")
    expect(page.locator(".card")).to_have_count(4)
    for view in views:
        page.locator(f'a[href="#{view["id"]}"]').click()
        expect(page.locator(".meta .badge")).to_have_text(view["state"])
        expect(page.locator(".numbers strong")).to_have_text("102")
        expect(page.locator(".done")).to_have_count(2)
        expect(page.locator(".plot")).to_be_visible()
        expect(page.locator(".event")).to_contain_text("缓存与推送一致")
        if view["state"] == "异常":
            expect(page.locator(".message")).to_contain_text(view["message"])
            expect(page.locator("p.loss")).to_have_text(view["fault"])
        page.locator(".back").click()
    assert not errors, errors
    browser.close()
    print("Chrome: 4 projections passed")
