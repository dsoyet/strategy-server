"""Read-only acceptance script. Install separately from application releases."""

from collections import deque


def run(engine):
    values = deque(maxlen=60)
    for count, tick in enumerate(engine.quotes(), 1):
        if count == 1:
            engine.event("收到有效行情")
        values.append(tick.last_price)
        engine.ui(
            metrics=[["当前价格", str(tick.last_price)], ["已采样", count, "笔"]],
            series=[["价格", list(values)]],
            window=[str(count - len(values) + 1), str(count)],
            stage="连续采样",
            message="等待下一笔有效报价",
            rpc=True,
            fault=None,
        )
