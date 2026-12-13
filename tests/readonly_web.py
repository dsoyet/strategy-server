"""Browser regression on the production entry point. No live URL or token."""

import json
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

web = Path(__file__).resolve().parents[1] / "web"
origin = "https://test.invalid/strategy/"
html = (
    (web / "index.html")
    .read_text(encoding="utf8")
    .replace(
        '<script src="scenarios.js"></script>',
        "<script>window.managed=window.production=true</script>",
    )
    .replace("模拟数据", "生产环境")
)

with sync_playwright() as pw:
    browser = pw.chromium.launch(channel="chrome")
    for width in [1440, 390, 320]:
        page = browser.new_page(viewport={"width": width, "height": 900})
        page.set_default_timeout(4000)
        requests = []
        errors = []
        sockets = []

        def serve(route):
            url = route.request.url
            requests.append(url)
            if url == origin:
                route.fulfill(content_type="text/html;charset=utf-8", body=html)
            elif url in [origin + "app.js", origin + "style.css"]:
                route.fulfill(path=web / url.rsplit("/", 1)[1])
            elif url == origin + "api/status":
                route.fulfill(json={"items": []})
            else:
                route.abort()

        live = []
        snapshot = dict(
            items=[],
            version="生产环境",
            services=dict(
                rpc=True,
                execution=True,
                gateways={
                    "TEST": "READY",
                    "SECOND": "CONNECTING",
                    "THIRD": "DISCONNECTED",
                },
            ),
        )

        def stream(socket):
            live.append(socket)
            sockets.append(socket.url)
            socket.send(json.dumps(snapshot))

        page.on("pageerror", lambda e: errors.append(str(e)))
        page.route("**/*", serve)
        page.route_web_socket("**/*", stream)
        page.goto(origin)
        expect(page.locator("main")).to_contain_text("当前分类没有策略")
        expect(page.locator(".demo")).to_have_text("生产环境")
        page.get_by_text("新建策略").click()
        area = page.locator("textarea")
        area.fill("def run(engine): pass")
        expect(area).to_have_value("def run(engine): pass")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.get_by_text("取消", exact=True).click()
        page.get_by_text("系统状态", exact=True).first.click()
        expect(page.locator("main")).to_contain_text("无运行进程")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        body = page.locator("body").inner_text()
        assert all(t not in body for t in ("SIM_A", "待启动", "未授权"))

        def status(label, expected):
            expect(
                page.locator("tr")
                .filter(has=page.get_by_text(label, exact=True))
                .locator("td")
                .last
            ).to_have_text(expected)

        status("Trading Server RPC", "已连接")
        status("Gateway · TEST", "已就绪")
        status("Gateway · SECOND", "连接中")
        status("Gateway · THIRD", "已断开")
        status("行情", "无订阅")
        status("Web / Manager", "运行正常")
        status("生产实盘执行", "已开启")
        live[0].send(
            json.dumps(
                dict(
                    snapshot,
                    services=dict(rpc=False, execution=False),
                    items=[
                        dict(
                            alive=True,
                            id="test",
                            name="test",
                            metrics=[],
                            markets={"X": "live"},
                        )
                    ],
                )
            )
        )
        status("行情", "正常")
        status("Trading Server RPC", "连接中断")
        status("生产实盘执行", "已关闭")
        live[0].send(json.dumps(dict(snapshot, services={})))
        status("Trading Server RPC", "未知")
        status("生产实盘执行", "未知")
        assert set(requests) == {
            origin,
            origin + "app.js",
            origin + "style.css",
            origin + "api/status",
        }, requests
        assert sockets == ["wss://test.invalid/strategy/ws"] and not errors, (
            sockets,
            errors,
        )
        page.evaluate("location.hash='home'")
        item = dict(
            id="one",
            name="追踪",
            kind="长期",
            age="只读",
            state="已停止",
            end="today",
            risk=["只读", "未查询", "未查询"],
            source="",
            log="",
            installation="v1",
        )
        kinds = ("一次性", "长期", "组合")
        items = [
            item | dict(id=str(i), kind=k, name=k + "测试") for i, k in enumerate(kinds)
        ]
        live[0].send(json.dumps({"items": items}))
        for kind in kinds:
            page.get_by_role("button", name=kind, exact=True).click()
            expect(page.locator("a.card")).to_have_count(1)
            expect(page.locator("a.card h3")).to_have_text(kind + "测试")
        page.get_by_role("button", name="全部", exact=True).click()
        expect(page.locator("a.card")).to_have_count(3)
        live[0].send(json.dumps({"items": [item]}))
        page.get_by_text("追踪", exact=True).click()
        expect(page.get_by_text("启动策略", exact=True)).to_be_visible()
        order = ["TEST.123", "ONE.LOCAL", "买开", "2", "10", "未确认"]
        live[0].send(json.dumps({"items": [item | {"orders": [order]}]}))
        page.get_by_text("委托与成交", exact=True).click()
        expect(page.get_by_text("未确认", exact=True)).to_be_visible()
        expect(page.get_by_text("ONE.LOCAL", exact=True)).to_be_visible()
        expect(page.locator("details[open]")).to_contain_text("暂无成交")
        order[-1] = "部分成交"
        fill = ["2026-01-01 12:00:00", "TEST.123", "1", "9.5"]
        live[0].send(
            json.dumps({"items": [item | {"orders": [order], "fills": [fill]}]})
        )
        expect(page.get_by_text("部分成交", exact=True)).to_be_visible()
        expect(page.get_by_text("9.5", exact=True)).to_be_visible()
        live[0].send(json.dumps({"items": [item | {"hasState": True}]}))
        for text in ("全新启动", "恢复运行"):
            expect(page.get_by_text(text, exact=True)).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        live[0].send(json.dumps({"items": [item | dict(legacy=True)]}))
        expect(page.locator("main")).to_contain_text("旧版源码")
        expect(page.get_by_text("启动策略", exact=True)).to_have_count(0)
        assert not errors, errors
        page.close()
        print(width, "production passed")
    browser.close()
