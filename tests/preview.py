"""Run against the local static preview. Screenshots stay outside the repo."""
from pathlib import Path
from tempfile import gettempdir
from playwright.sync_api import sync_playwright, expect

with sync_playwright() as api:
    browser = api.chromium.launch(channel="chrome")
    for width in (1440, 390, 320):
        page = browser.new_page(viewport={"width":width,"height":950})
        page.set_default_timeout(3000)
        errors = []
        page.on("pageerror", lambda err: errors.append(str(err)))
        page.on("request", lambda req: errors.append(req.url) if not req.url.startswith("http://127.0.0.1:8765/") else None)
        page.goto("http://127.0.0.1:8765/")
        def check(name):
            assert page.evaluate("document.documentElement.scrollWidth<=innerWidth"), (width,name)
            page.screenshot(path=Path(gettempdir())/f"strategy-{width}-{name}.png")
        def click(label):
            page.get_by_text(label,exact=True).first.click()
        expect(page.locator(".card")).to_have_count(5)
        check("home")
        click("组合")
        expect(page.locator(".card")).to_have_count(2)
        click("全部")
        click("ANT 做空机会")
        expect(page.locator(".plot")).to_be_visible()
        check("detail")
        for name in ("策略源码 · 示例片段","运行日志","委托与成交","策略参数"):
            click(name)
        page.locator("input").fill("7")
        click("保存")
        expect(page.locator("details p")).to_contain_text("已保存 7")
        click("停止策略")
        expect(page.locator(".risk")).to_contain_text("空 10 股")
        click("启动策略")
        click("策略参数")
        expect(page.locator("details p")).to_contain_text("本次参数 7")
        click("系统状态")
        click("沪铜跨期套利 · 远月行情中断　›")
        click("停止策略")
        expect(page.locator(".risk")).to_contain_text("1 笔")
        click("归档")
        page.reload()
        expect(page.locator(".badge")).to_have_text("已归档")
        click("历史归档")
        expect(page.locator(".archive")).to_have_count(2)
        click("沪铜跨期套利")
        click("恢复归档")
        expect(page.locator(".badge")).to_have_text("已停止")
        expect(page.locator(".risk")).to_contain_text("1 笔")
        check("restored")
        assert not errors,errors
        page.close()
        print(width, "passed")
    browser.close()
