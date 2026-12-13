from collections import deque
from math import isfinite


def run(engine):
    prices = deque(maxlen=60)
    for tick in engine.quotes():
        prices.append(tick.last_price)
        accounts = engine.get_all_accounts() or ()
        ready = any(isfinite(a.balance) and isfinite(a.available) for a in accounts)
        engine.ui(
            metrics=[
                ["最新价", f"{tick.last_price:.2f}", "USDT"],
                ["账户快照", "已读取" if ready else "等待中"],
            ],
            stage="价格监控",
            message=tick.vt_symbol,
            series=[["最新价", list(prices)]],
        )
