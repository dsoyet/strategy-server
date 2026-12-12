from collections import deque


def run(engine):
    spread = deque(maxlen=60)
    for tick in engine.quotes():
        bid, ask = tick.bid_price_1, tick.ask_price_1
        if not 0 < bid <= ask:
            engine.ui(
                stage="等待盘口", message="买一或卖一不可用", metrics=[], series=[]
            )
            continue
        spread.append(round(ask - bid, 8))
        engine.ui(
            metrics=[
                ["买卖价差", f"{ask - bid:.2f}", "USDT"],
                ["相对价差", f"{20000 * (ask - bid) / (ask + bid):.4f}", "bp"],
            ],
            stage="盘口监控",
            message=tick.vt_symbol,
            series=[["买卖价差", list(spread)]],
        )
