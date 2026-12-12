"""Execute every contract example against finite synthetic paths. Never call a gateway."""

import ast
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import re
import sys
import threading
from types import SimpleNamespace

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
from production.state import encode_state
from production.admin import parse, validate
from production.isolated import validate_ui, run as isolated

caps = dict(gateway="LAB", symbols=["A.LOCAL", "B.LOCAL"])


class Fixture:
    fixture = True

    def __init__(self, prices, unknown=False):
        self.prices = prices
        self.cache = {}
        self.ui_rows = []
        self.events = []
        self.orders = {}
        self.unknown = unknown
        self.stopping = threading.Event()
        self.stream = self.feed()

    saved = None

    def save_state(self, state):
        self.saved = encode_state(state)

    def load_state(self):
        return json.loads(self.saved) if self.saved else None

    def clear_state(self):
        self.saved = None

    def quotes(self):
        return self.stream

    def wait_quote(self, timeout=1.0):
        current = next(self.stream, None)
        if current is None:
            self.stopping.wait(timeout)
        return current

    def market_state(self):
        return {s: "live" for s in self.cache}

    def get_all_accounts(self):
        return ()

    def feed(self):
        for i, p in enumerate(self.prices):
            s, p = p if isinstance(p, tuple) else ("A.LOCAL", p)
            t = SimpleNamespace(
                vt_symbol=s,
                last_price=p,
                ask_price_1=p,
                bid_price_1=p,
                bid_volume_1=10,
                ask_volume_1=10,
                volume=100,
                open_interest=0,
                datetime=datetime(2026, 1, 1, tzinfo=timezone.utc)
                + timedelta(days=i if len(self.prices) > 60 else 0, milliseconds=i),
            )
            self.cache[s] = t
            yield t

    def ui(self, **fields):
        validate_ui(fields)
        self.ui_rows.append(fields)

    def event(self, text):
        self.events.append(text)

    def get_tick(self, s):
        return self.cache.get(s)

    def submit(self, key, **order):
        assert key not in self.orders
        assert order["order_type"] == "LIMIT" and order["volume"] == "100"
        assert order["time_in_force"] == "DAY"
        rule = self.info["rules"][order["vt_symbol"]]
        assert order["direction"] + ":" + order["offset"] in rule["sides"]
        lo, hi = map(float, rule["limit_range"])
        assert lo <= float(order["price"]) <= hi
        self.orders[key] = order
        return dict(state="UNKNOWN" if self.unknown else "ACCEPTED")

    def operation(self, key):
        assert key in self.orders and not self.unknown
        return dict(state="FILLED")

    def read(self, table):
        assert table == "positions"
        return dict(
            state="live",
            items=[
                dict(
                    vt_symbol="A.LOCAL",
                    direction="LONG",
                    volume=200 - len(self.orders) * 100,
                    frozen=0,
                )
            ],
        )


class Desk(Fixture):
    cancelled = False

    def read(self, table):
        assert table in ("positions", "orders", "trades")
        return dict(items=[], state="live")

    def submit(self, key, **order):
        return super().submit(key, **order) | {"vt_orderid": "LAB.1"}

    def operation(self, key):
        assert key == "entry" and not self.unknown
        return dict(state="CANCELLED" if self.cancelled else "PARTIALLY_FILLED")

    def cancel(self, key, oid):
        assert (key, oid) == ("exit", "LAB.1") and not self.cancelled
        self.cancelled = True
        return dict(state="CANCELLED")


paths = [
    [8, 10],
    [9, ("B.LOCAL", 10), 12],
    [11, 10, 10, 9, 9],
    [11, 12, 14, 13, 13],
    [9, ("B.LOCAL", 10), 10, 10],
    list(range(1, 66)),
    [8, 9],
    [10, 12, 11],
    [10],
]
sources = re.findall(
    r"```python\n(.*?)```", (root / "STRATEGY_API.md").read_text(encoding="utf8"), re.S
)
assert len(sources) == len(paths)
for i, (source, prices) in enumerate(zip(sources, paths, strict=True), 1):
    info = ast.literal_eval(
        next(
            n.value
            for n in ast.parse(source).body
            if isinstance(n, ast.Assign) and n.targets[0].id == "STRATEGY"
        )
    )
    validate(info, source, "LAB")
    fixture = Fixture(prices)
    fixture.info = info
    scope = {}
    exec(compile(source, f"example-{i}", "exec"), scope)
    if "submit" in info["permissions"]:
        try:
            parse(source, caps)
        except ValueError:
            pass
        else:
            raise AssertionError("accepted without regional trading account")
        if i == 9:
            policy = dict(account="FIXTURE", types=["LIMIT"], sides=["LONG:OPEN"])
            catalog = caps | dict(declaration=policy, state="READY")
            assert parse(source, catalog) == info
            for invalid in [
                source.replace("FIXTURE", "OTHER"),
                source.replace("LONG:OPEN", "SHORT:OPEN"),
                source.replace("LIMIT", "MARKET"),
                source.replace('"max_volume": "100"', '"max_volume": "101"'),
                source.replace('["9", "10"]', '["11", "10"]'),
            ]:
                try:
                    parse(invalid, catalog)
                except ValueError:
                    continue
                raise AssertionError("invalid risk declaration")
            for unknown in [True, False]:
                api = Desk(prices, unknown)
                api.info = info
                if sys.platform == "linux":
                    isolated(api, source)
                else:
                    scope["run"](api)
                assert len(api.orders) == 1 and api.cancelled != unknown and api.events
                assert api.load_state()["pending"] == ("entry" if unknown else "exit")
                assert ("UNKNOWN" if unknown else "CANCELLED") in api.events[-1]
            print(i, "passed")
            continue
        failed = Fixture(prices, unknown=True)
        failed.info = info
        scope["run"](failed)
        assert len(failed.orders) == 1
        scope["run"](fixture)
        assert len(fixture.orders) == 2
        if i == 5:
            assert [v["vt_symbol"] for v in fixture.orders.values()] == caps["symbols"]
        try:
            scope["run"](object())
        except RuntimeError:
            pass
        else:
            raise AssertionError("fixture guard missing")
    else:
        assert parse(source, caps) == info
        if sys.platform == "linux":
            isolated(fixture, source)
        else:
            scope["run"](fixture)
        assert fixture.ui_rows[-1]["series"] and fixture.events
        if i == 8:
            assert fixture.load_state() == dict(schema=1, peak=12, phase="已触发")
            assert len(fixture.events) == 1
            restored = Fixture([9, 8])
            restored.saved = fixture.saved
            if sys.platform == "linux":
                isolated(restored, source)
            else:
                scope["run"](restored)
            assert not restored.events and restored.ui_rows[-1]["stage"] == "已触发"
            assert restored.saved == fixture.saved
        if i == 7:
            assert fixture.ui_rows[-1]["stage"] == "到期" and len(fixture.ui_rows) >= 2
            assert fixture.ui_rows[-1]["series"][0][1] == [8, 9]
            assert fixture.events == ["观察期结束"]
    print(i, "passed")


if sys.platform == "linux":
    # Existing, same-UID files distinguish an actual access denial from a missing path.
    with TemporaryDirectory() as directory:
        names = [
            "other/history.sqlite",
            "web/manager.sqlite",
            "credentials/leaf",
            "service/private",
        ]
        for name in names:
            path = Path(directory, name)
            path.parent.mkdir()
            path.write_text("synthetic marker")
            assert path.read_text() == "synthetic marker"
        fixture = Fixture([])
        isolated(
            fixture,
            f"""
def run(engine):
    import socket
    for name in {names!r}:
        try:
            open({directory!r} + "/" + name, "rb").close()
        except PermissionError:
            continue
        raise AssertionError("file access")
    try:
        socket.socket()
    except PermissionError:
        engine.event("sandbox verified")
""",
        )
        assert fixture.events == ["sandbox verified"], fixture.events
        print("sandbox passed")
