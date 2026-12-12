"""Multiplex one RoutedRpcGateway. Every symbol owns its lease and fresh quote."""

from time import monotonic, time


class Markets:
    def __init__(self, manifest, gateway, engine, stop, event, publish):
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

    def get_tick(self, symbol):
        if symbol not in self.limit:
            raise PermissionError("SYMBOL_FORBIDDEN")
        tick = self.cache.get(symbol)
        if tick and self.online and self.fresh(symbol, tick):
            return tick
        return None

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
        except Exception:
            self.event(symbol + " 释放未确认，等待超时")

    def close(self):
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
                self.cache.pop(symbol, None)
                self.renew[symbol] = now + 3
                if old:
                    self.release(symbol, self.leases.pop(symbol))
                return "unavailable", None
            self.leases[symbol] = lease["lease_id"]
            self.renew[symbol] = now + lease["idle_seconds"] / 2
            if old:
                self.release(symbol, old)
                if symbol not in self.renewed:
                    self.event(symbol + " 行情租约已续期")
                    self.renewed.add(symbol)
            else:
                self.event(symbol + " 行情租约已取得")
        if symbol not in self.leases:
            return "unavailable", None
        tick = self.engine.get_tick(symbol)
        if self.fresh(symbol, tick) and tick.datetime.timestamp() > self.last.get(
            symbol, 0
        ):
            self.last[symbol] = tick.datetime.timestamp()
            self.cache[symbol] = tick
            return "live", tick
        if self.get_tick(symbol):
            return "live", None
        self.cache.pop(symbol, None)
        return "stale", None

    def poll(self):
        states = {}
        changed = []
        for symbol in self.symbols:
            if self.stop.is_set():
                return []
            state, tick = self.sample(symbol)
            states[symbol] = state
            if tick:
                changed.append(tick)
        if self.states != states or self.view_renewed != self.renewed:
            self.states = states
            self.view_renewed = self.renewed.copy()
            fields = dict(
                markets=dict(states), rpc=True, renewed=len(self.renewed) == len(states)
            )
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
        return changed

    def quotes(self, address):
        self.view_renewed = set()
        while not self.stop.is_set():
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
                if self.gateway.remote_status["state"] != "READY":
                    raise ConnectionError()
                for tick in self.poll():
                    if not self.stop.is_set() and self.get_tick(tick.vt_symbol) is tick:
                        yield tick
                self.stop.wait(0.25)
            except Exception as exc:
                if self.online or not self.states:
                    self.event("连接或租约中断 " + type(exc).__name__)
                self.online = False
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
                self.cache.clear()
                self.renew.clear()
                self.stop.wait(3)
