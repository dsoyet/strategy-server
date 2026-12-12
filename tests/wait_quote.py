"""Timed and event-driven waits, including a blocked RPC and the real Linux child."""

import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event, Thread
from time import monotonic, sleep
from types import SimpleNamespace
from unittest.mock import Mock, patch

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
from vnpy.trader.event import EVENT_TICK

from production.isolated import run as isolated
from production.markets import Markets, StopEvent

A, B = "ONE.LOCAL", "TWO.LOCAL"


def tick(symbol=A, price=10, age=0, gateway="LAB"):
    return SimpleNamespace(
        vt_symbol=symbol,
        gateway_name=gateway,
        datetime=datetime.now(UTC) - timedelta(seconds=age),
        last_price=price,
        volume=100,
        open_interest=0,
        bid_price_1=price,
        ask_price_1=price,
        bid_volume_1=1,
        ask_volume_1=1,
    )


@contextmanager
def feed(symbols=(A,), block=None):
    ready = Event()
    stop = StopEvent()
    rpc = Mock()
    rpc.release_market_data.return_value = {
        "released": True,
        "upstream": "release_requested",
    }

    def acquire(gate, symbol, live, timeout):
        if block and symbol == symbols[-1]:
            block[0].set()
            assert block[1].wait(5)
        return {"lease_id": symbol, "idle_seconds": 60}

    rpc.acquire_market_data.side_effect = acquire
    gateway = SimpleNamespace(
        client=rpc, remote_status={"state": "READY"}, connect=Mock()
    )
    engine = SimpleNamespace(event_engine=Mock(), get_tick=Mock(return_value=None))
    book = Markets(
        {"gateway": "LAB", "symbols": list(symbols), "stale_seconds": {A: 1, B: 4}},
        gateway,
        engine,
        stop,
        lambda msg: None,
        lambda **k: ready.set(),
        "unused",
    )

    def emit(q):
        key, handler = engine.event_engine.register.call_args.args
        assert key == EVENT_TICK
        handler(SimpleNamespace(data=q))

    try:
        assert book.wait_quote(0) is None
        assert (block[0] if block else ready).wait(3)
        yield book, emit, rpc
    finally:
        if block:
            block[1].set()
        book.close()
        assert not book.thread.is_alive()
        gateway.connect.assert_called_once()
        engine.event_engine.register.assert_called_once()
        engine.event_engine.unregister.assert_called_once_with(EVENT_TICK, book.on_tick)
        assert not book.leases


def verify_waits():
    with feed((A, B)) as (book, emit, rpc):
        for invalid in (True, None, -1, 1e30, float("inf"), float("nan"), "1"):
            try:
                book.wait_quote(invalid)
            except ValueError:
                continue
            raise AssertionError("invalid timeout accepted")
        emit(tick(price=0))
        emit(tick(age=5))
        emit(tick(gateway="other"))
        emit(tick("OTHER.LOCAL"))
        assert book.wait_quote(0) is None
        start = monotonic()
        with patch(
            "production.markets.time",
            side_effect=AssertionError("deadline used wall time"),
        ):
            assert book.wait_quote() is None
        elapsed = monotonic() - start
        assert 0.98 <= elapsed < 1.5, elapsed
        for _ in range(8):
            assert book.wait_quote(0.01) is None
        assert len(rpc.mock_calls) == rpc.acquire_market_data.call_count == 2
        print(
            f"quiet default {elapsed:.3f}s, 9 waits, 2 initial leases, no additional RPC"
        )
        with ThreadPoolExecutor(1) as pool:
            blocked = pool.submit(book.wait_quote, 2)
            sleep(0.04)
            assert not blocked.done()
            q = tick(B)
            sent = monotonic()
            emit(q)
            assert blocked.result(0.5) is q
            latency = monotonic() - sent
            assert latency < 0.2
            print(f"event wake {latency * 1000:.2f}ms")
            emit(q)
            emit(tick(B, age=0.3))
            assert book.wait_quote(0) is None
            first = tick(A)
            emit(first)
            assert next(book.quotes()) is first
            assert book.wait_quote(0) is None
            emit(tick(A, age=-5))
            assert book.wait_quote(0) is None
            emit(tick(B, 12))
            emit(tick(A, 13))
            sleep(0.002)
            emit(tick(B, 14))
            assert book.wait_quote(0).last_price == 14
            assert book.wait_quote(0).last_price == 13
            assert book.get_tick(A).last_price == 13
            with patch(
                "production.markets.time",
                return_value=datetime.now(UTC).timestamp() + 2,
            ):
                assert book.market_state() == {A: "stale", B: "live"}
                assert book.get_tick(A) is None
            assert len(rpc.mock_calls) == 2
            blocked = pool.submit(book.wait_quote, 60)
            sleep(0.04)
            assert not blocked.done()
            now = monotonic()
            book.stop.set()
            assert blocked.result(0.5) is None
            assert next(book.quotes(), None) is None
            print(f"stop wake {(monotonic() - now) * 1000:.2f}ms")
    assert rpc.release_market_data.call_count == 2

    # One slow leg must not hold the delivery lock or extend timer deadlines.
    block = Event(), Event()
    with feed((A, B), block) as (book, emit, rpc):
        start = monotonic()
        assert book.wait_quote(0.06) is None
        assert 0.05 <= monotonic() - start < 0.3
        emit(tick(A))
        assert book.wait_quote(0.1).vt_symbol == A
        assert not block[1].is_set()
        block[1].set()
    print("timer and first leg responsive while second acquisition blocked")

    with feed() as (book, emit, rpc):

        def stream():
            while not book.stop.wait(0.003):
                emit(tick())

        thread = Thread(target=stream, daemon=True)
        thread.start()
        try:
            deadline = monotonic() + 0.06
            count = 0
            for _ in range(5):
                while monotonic() < deadline:
                    if book.wait_quote(max(0, deadline - monotonic())):
                        count += 1
                deadline += 0.06
            assert count > 10 and len(rpc.mock_calls) == 1
            print("5 deadlines under continuous ticks", count)
        finally:
            book.stop.set()
            thread.join()


def verify_closed_session():
    # No ticks at all. A script can still refresh account/position views,
    # expire order/leg deadlines, close the entry window and end naturally.
    with feed() as (book, _, rpc):
        api = SimpleNamespace(wait_quote=book.wait_quote, read=Mock(), ui=Mock())
        start = monotonic()
        order_due, leg_due, cutoff, finish = [
            start + d for d in (0.04, 0.08, 0.12, 0.16)
        ]
        checks = []
        while True:
            now = monotonic()
            for label, deadline in (
                ("order", order_due),
                ("leg", leg_due),
                ("cutoff", cutoff),
            ):
                if now >= deadline and label not in checks:
                    checks.append(label)
            if now >= finish:
                break
            assert api.wait_quote(min(0.03, finish - now)) is None
            api.read("accounts")
            api.read("positions")
            api.ui(stage="closed")
        assert checks == ["order", "leg", "cutoff"] and api.ui.call_count >= 1
        assert api.read.call_count == 2 * api.ui.call_count
        assert not book.stop.is_set() and len(rpc.mock_calls) == 1
    print("closed session: deadlines, queries, UI and natural completion passed")


def verify_child():
    with feed() as (book, emit, rpc):
        messages = []
        waiting = Event()

        def log(text):
            messages.append(text)
            if text == "ready":
                emit(tick())
            if text == "stopping":
                waiting.set()

        api = SimpleNamespace(
            stopping=book.stop,
            event=log,
            quotes=book.quotes,
            wait_quote=book.wait_quote,
        )
        script = """
def run(engine):
    import time
    start=time.monotonic()
    assert engine.wait_quote(timeout=0.07) is None
    assert time.monotonic()-start>=0.06
    engine.event("ready")
    assert engine.wait_quote().last_price==10
    assert engine.wait_quote(0) is None
    engine.event("stopping")
    assert engine.wait_quote(30) is None
    assert engine.stopping.is_set()
    engine.event("stopped")
"""
        with ThreadPoolExecutor(1) as pool:
            result = pool.submit(isolated, api, script)
            assert waiting.wait(4), messages
            sleep(0.04)
            book.stop.set()
            result.result(1)
        assert messages == ["ready", "stopping", "stopped"] and len(rpc.mock_calls) == 1
        print("isolated Python child: quiet timeout, tick and stop passed")


if __name__ == "__main__":
    verify_waits()
    verify_closed_session()
    if sys.platform == "linux":
        verify_child()
