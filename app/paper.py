"""Reviewed simulation only. No live gateway or broker credentials."""


def run(engine):
    ui = engine.ui
    pending = None
    for i, tick in enumerate(engine.quotes(), 1):
        if not engine.authorized():
            ui.event("授权已失效，停止生成交易意图")
            return
        if i == 1:
            engine.intent("buy", price=105, qty=1)
            ui.event("买入限价 105，已模拟成交 1 手")
        elif i == 2:
            pending = engine.intent("buy", price=90, qty=1)
            ui.event("买入限价 90，挂单 1 手")
        elif i == 4:
            engine.intent("cancel", oid=pending)
            ui.event("已撤销本实例的首笔挂单")
        elif i == 6:
            engine.intent("buy", price=90, qty=1)
            ui.event("保留 1 手买入挂单")
        ui.metric("模拟价格", f"{tick.last_price:.2f}")
        ui.step("模拟成交", True)
        ui.step("撤销首笔挂单", i >= 4)
        ui.step("保留新挂单", i >= 6)
        ui.message(
            "观察中" if i >= 6 else "模拟执行",
            "不再报单，等待停止或授权到期" if i >= 6 else "等待下一笔报价",
        )
        ui.publish()
