"""Loaded by the official ScriptEngine. No module-level trading or I/O."""

from queue import Empty
from time import monotonic


def run(engine):
    ui = engine.ui
    try:
        ui.message("等待行情", "等待两次有效报价")
        ui.save("ready")
        engine.ready.set()
        samples = []
        deadline = monotonic() + 25
        while engine.strategy_active:
            if monotonic() > deadline:
                raise TimeoutError("feed timeout")
            try:
                tick = engine.inbox.get(timeout=0.05)
            except Empty:
                continue
            # Only count the two named test pulses, never an initial snapshot.
            if tick.last_price != 101 + len(samples):
                continue
            cached = engine.get_tick(tick.vt_symbol)
            assert (
                cached.gateway_name == "SIM_A" and cached.last_price == tick.last_price
            )
            samples.append(tick.last_price)
            if len(samples) == 1:
                engine.first.set()
                continue
            ui.metric("最新价", cached.last_price)
            ui.step("接收行情", True)
            ui.step("本地缓存核对", True)
            ui.chart("模拟价格", samples, ["第 1 笔", "第 2 笔"])
            ui.message("缓存已核对", "已收到两次推送")
            ui.view["events"] = [["第 2 笔", "缓存与推送一致"]]
            ui.view["log"] = "两次行情均从本地 OMS 读取"
            ui.save("observed")
            engine.observed.set()
            if engine.mode == "natural":
                return
            if engine.mode == "failure":
                raise ValueError("simulated failure")
    except Exception as exc:
        engine.failure = type(exc).__name__
        raise
