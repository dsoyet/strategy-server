"""Compare the same simulated screens in the same Chrome, with no stored images."""

import subprocess
from pathlib import Path

from playwright.sync_api import sync_playwright

root = Path(__file__).resolve().parents[1]
assets = ("index.html", "style.css", "app.js", "scenarios.js")
accepted = {
    name: subprocess.check_output(["git", "show", "ui-v1:web/" + name], cwd=root)
    for name in assets
}
current = {name: (root / "web" / name).read_bytes() for name in assets}
screens = ("home", "ant", "pair", "cu", "history", "old", "system")


def render(browser, files, width):
    page = browser.new_page(viewport={"width": width, "height": 900})

    def serve(route):
        name = route.request.url.split("?")[0].split("/")[-1]
        mime = {"html": "text/html", "css": "text/css", "js": "text/javascript"}
        if name in files:
            route.fulfill(
                body=files[name],
                content_type=mime[name.split(".")[-1]] + "; charset=utf-8",
            )
        else:
            route.abort()

    page.route("**/*", serve)
    shots = {}
    for screen in screens:
        page.goto("http://localhost/index.html?view=" + screen + "#" + screen)
        page.locator("h1").wait_for(timeout=3000)
        shots[screen] = page.screenshot(full_page=True)
    page.close()
    return shots


with sync_playwright() as api:
    chrome = api.chromium.launch(channel="chrome")
    for width in (1440, 390, 320):
        expected = render(chrome, accepted, width)
        actual = render(chrome, current, width)
        changed = [name for name in screens if expected[name] != actual[name]]
        assert not changed, (width, changed)
        print(width, len(screens), "identical")
    chrome.close()
