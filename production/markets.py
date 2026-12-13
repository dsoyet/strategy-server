"""Multiplex one RoutedRpcGateway. Every symbol owns its lease and fresh quote."""

from threading import TIMEOUT_MAX, Condition, Event, Thread
from time import monotonic, time


class StopEvent(Event):
    """One signal for the running script, its quote waiters."""

    def __init__(self):
        super().__init__()
        self.changed = Condition()

    def set(self):
        super().set()
        with self.changed:
            self.changed.notify_all()


class Markets:
    def __init__(self, manifest, gateway, engine, stop, event, publish, address):
        self.address = address
        self.changed = stop.changed
        self.closed = Event()
        self.pending = {}
        self.thread = None
        self.gateway = gateway
        self.engine = engine
        self.gate = manifest["gateway"]
        self.symbols = manifest.get("symbols") or [manifest["symbol"]]
        self.limit = {
            s: manifest.get("stale_seconds", {}).get(s, 3) for s in self.symbols
        }
        self.stop = stop
        self.event = event
        self.publish = publish
        self.leases = {}
        self.renew = {}
        self.renewed = set()
        self.cache = {}
        self.last = {}
        self.states = {}
        self.view_renewed = set()
        self.online = False
        self.initial = Event()

    def start(self):
        from vnpy.event import Event as Message

        # Queue a marker after the RPC snapshot so one-shot scripts see the OMS cache.
        marker = "strategy.snapshot"

        def synced(_):
            with self.changed:
                self.initial.set()
                self.changed.notify_all()

        self.engine.event_engine.register(marker, synced)
        self.marker = Message(marker)
        try:
            self._next(monotonic())
            with self.changed:
                self.changed.wait_for(
                    lambda: self.initial.is_set() or self.stop.is_set(), timeout=12
                )
        finally:
            self.engine.event_engine.unregister(marker, synced)

    def subscribe(self, vt_symbols):
        with self.changed:
            for symbol in vt_symbols:
                if symbol not in self.limit:
                    if not self.engine.get_contract(symbol):
                        raise ValueError("UNKNOWN_CONTRACT")
                    self.limit[symbol] = 3
                    self.symbols = [*self.symbols, symbol]

    def get_tick(self, symbol):
        if symbol not in self.limit:
            return None
        with self.changed:
            tick = self.cache.get(symbol)
            if tick and self.ready() and self.fresh(symbol, tick):
                return tick
            return None

    def ready(self):
        return self.online and self.gateway.remote_status["state"] == "READY"

    def market_state(self):
        with self.changed:
            if not self.ready():
                return dict.fromkeys(self.symbols, "offline")
            return {
                s: "live"
                if self.get_tick(s)
                else "stale"
                if s in self.leases
                else "unavailable"
                for s in self.symbols
            }

    def on_tick(self, event):
        self.offer(event.data)

    def offer(self, tick):
        # The EventEngine must never wait for an RPC or a disk write.
        if not tick or tick.vt_symbol not in self.limit:
            return
        symbol = tick.vt_symbol
        with self.changed:
            if (
                self.closed.is_set()
                or not self.ready()
                or symbol not in self.leases
                or not self.fresh(symbol, tick)
                or tick.datetime.timestamp() <= self.last.get(symbol, 0)
            ):
                return
            self.last[symbol] = tick.datetime.timestamp()
            self.cache[symbol] = tick
            # Bound backlog to one latest tick per symbol. Replacing a hot
            # symbol retains its queue position so quieter legs cannot starve.
            self.pending[symbol] = tick
            self.changed.notify_all()

    def wait_quote(self, timeout=1.0):
        if type(timeout) not in (int, float) or not 0 <= timeout <= TIMEOUT_MAX:
            raise ValueError("invalid quote timeout")
        return self._next(monotonic() + timeout)

    def _next(self, deadline):
        with self.changed:
            if (
                self.thread is None
                and not self.closed.is_set()
                and not self.stop.is_set()
            ):
                from vnpy.trader.event import EVENT_TICK

                self.engine.event_engine.register(EVENT_TICK, self.on_tick)
                self.thread = Thread(target=self.maintain, name="market-leases")
                self.thread.start()
            while not self.stop.is_set() and not self.closed.is_set():
                while self.pending:
                    symbol = next(iter(self.pending))
                    tick = self.pending.pop(symbol)
                    if self.get_tick(symbol) is tick:
                        return tick
                remaining = None if deadline is None else deadline - monotonic()
                if remaining is not None and remaining <= 0:
                    return None
                self.changed.wait(remaining)
        return None

    def quotes(self):
        while (tick := self._next(None)) is not None:
            yield tick

    def fresh(self, symbol, tick):
        return bool(
            tick
            and tick.gateway_name == self.gate
            and tick.vt_symbol == symbol
            and tick.datetime
            and tick.datetime.utcoffset() is not None
            and tick.last_price > 0
            and 0 <= time() - tick.datetime.timestamp() < self.limit[symbol]
        )

    def release(self, symbol, lease):
        try:
            reply = self.gateway.client.release_market_data(lease, timeout=2000)
            if not reply["released"] or reply["upstream"] == "release_failed":
                self.event(symbol + " 释放未确认")
            elif symbol not in self.leases:
                self.event(symbol + " 租约释放 " + reply["upstream"])
        except Exception:  # noqa: BLE001 - continue releasing other leases on driver errors
            self.event(symbol + " 释放未确认，等待超时")

    def close(self):
        with self.changed:
            self.closed.set()
            self.changed.notify_all()
        if self.thread:
            from vnpy.trader.event import EVENT_TICK

            self.engine.event_engine.unregister(EVENT_TICK, self.on_tick)
            self.thread.join()
        self.online = False
        for symbol in list(self.leases):
            self.release(symbol, self.leases.pop(symbol))

    def sample(self, symbol):
        now = monotonic()
        if now >= self.renew.get(symbol, 0):
            old = self.leases.get(symbol)
            try:
                lease = self.gateway.client.acquire_market_data(
                    self.gate, symbol, True, timeout=2500
                )
            except Exception as exc:
                if not any(
                    reason in str(exc)
                    for reason in (
                        "CONTRACT_NOT_AVAILABLE",
                        "MARKET_SUBSCRIPTION",
                        "MARKET_DISCONNECTED",
                    )
                ):
                    raise
                with self.changed:
                    self.cache.pop(symbol, None)
                    self.pending.pop(symbol, None)
                    self.leases.pop(symbol, None)
                self.renew[symbol] = now + 3
                if old:
                    self.release(symbol, old)
                return
            with self.changed:
                self.leases[symbol] = lease["lease_id"]
            # Pick up any initial snapshot that preceded the lease response.
            self.offer(self.engine.get_tick(symbol))
            self.renew[symbol] = now + lease["idle_seconds"] / 2
            if old:
                self.release(symbol, old)
                if symbol not in self.renewed:
                    self.event(symbol + " 行情租约已续期")
                    self.renewed.add(symbol)
            else:
                self.event(symbol + " 行情租约已取得")

    def poll(self):
        for symbol in self.symbols:
            if self.stop.is_set() or self.closed.is_set():
                return
            self.sample(symbol)
        states = self.market_state()
        if self.states != states or self.view_renewed != self.renewed:
            self.states = states
            self.view_renewed = self.renewed.copy()
            fields = {
                "markets": dict(states),
                "rpc": True,
                "renewed": len(self.renewed) == len(states),
            }
            stale = [s for s, state in states.items() if state != "live"]
            if stale:
                fields.update(
                    fault="等待有效行情 · " + "、".join(stale),
                    metrics=[],
                    series=[],
                    table=None,
                    stage="行情检查",
                    message="等待新报价",
                )
            else:
                fields.update(fault=None)
            self.publish(**fields)

    def maintain(self):
        address = self.address
        while not self.stop.is_set() and not self.closed.is_set():
            try:
                if not self.online:
                    if hasattr(self.gateway, "connection_setting"):
                        self.gateway.reconnect()
                    else:
                        self.gateway.connect(
                            {
                                "主动请求地址": address + ":4101",
                                "推送订阅地址": address + ":4102",
                            }
                        )
                    self.event("RPC 快照同步")
                    self.online = True
                    if hasattr(self, "marker") and not self.initial.is_set():
                        self.engine.event_engine.put(self.marker)
                if self.gateway.remote_status["state"] != "READY":
                    raise ConnectionError()
                self.poll()
                self.closed.wait(0.25)
            except Exception as exc:  # noqa: BLE001 - the feed must recover independently of the script
                if self.online or not self.states:
                    self.event("连接或租约中断 " + type(exc).__name__)
                with self.changed:
                    self.online = False
                    self.cache.clear()
                    self.pending.clear()
                    self.states = dict.fromkeys(self.symbols, "offline")
                self.publish(
                    rpc=False,
                    markets=self.states.copy(),
                    fault="连接或租约中断",
                    stage="等待恢复",
                    message="重新核对网关和订阅",
                    metrics=[],
                    series=[],
                    table=None,
                )
                self.renew.clear()
                self.closed.wait(3)
