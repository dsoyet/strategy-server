"""Read-only example loaded by ScriptTrader. The runner supplies fresh OMS ticks."""


def run(engine):
    ui = engine.ui
    from collections import deque

    prices = deque(maxlen=60)
    for count, tick in enumerate(engine.quotes(), 1):
        if count == 1:
            ui.event("收到首笔有效报价")
        prices.append(tick.last_price)
        samples = list(prices)
        ui.metric("当前价格", f"{tick.last_price:.2f}")
        ui.metric("已采样", count, "笔")
        if engine.limit:
            ui.metric("计划采样", engine.limit, "笔")
        ui.step("接收行情", True)
        ui.step("连续采样", count == engine.limit)
        ui.chart(
            "模拟价格", samples, [f"第 {count - len(samples) + 1} 笔", f"第 {count} 笔"]
        )
        ui.message("连续采样", "等待下一笔有效报价")
        ui.publish()
        if count == engine.limit:
            if engine.exercise_failure:
                raise RuntimeError("模拟脚本异常")
            return
