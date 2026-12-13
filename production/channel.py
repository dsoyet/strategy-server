"""Connect ScriptTrader's existing order route to the regional Trading Server."""

import json
import logging
from time import time
import os
import socket
from contextvars import ContextVar
from decimal import Decimal
from uuid import uuid4

from vnpy.trader.constant import OrderType


def request(method, gateway, payload):
    key = uuid4().hex
    data = json.dumps(
        dict(method=method, args=[key, gateway, payload]), allow_nan=False
    )
    if os.environ["REGION"] == "sin":
        client = socket.socket(socket.AF_UNIX)
        address = "/run/strategy-v1/trading.sock"
    elif os.environ["REGION"] == "sha":
        client = socket.socket()
        address = (os.environ["RPC_HOST"], 4199)
    else:
        raise ValueError("REGION")
    with client:
        client.settimeout(12)
        client.connect(address)
        try:
            client.sendall((data + "\n").encode())
            with client.makefile("rb") as stream:
                result = json.loads(stream.readline(65536))
        except (OSError, ValueError) as exc:
            raise RuntimeError(f"UNKNOWN {key} 请核对委托和成交") from exc
    if result["state"] in ("REJECTED", "UNKNOWN", "FAILED") or (
        method == "send_order" and not result.get("vt_orderid")
    ):
        error = RuntimeError(f"{result['state']} {key} {result.get('code', '')}")
        error.vt_orderid = result.get("vt_orderid")
        error.rejected = result["state"] == "REJECTED"
        raise error
    return result


def attach(engine, gateway, record=None):
    name = gateway.gateway_name
    native = engine.send_order
    cancel = engine.cancel_order
    options = ContextVar("order_options", default=(False, None, None))

    def ready():
        gateway._check_ready()
        if gateway.remote_status["state"] != "READY":
            raise ConnectionError("GATEWAY_NOT_READY")
        return gateway.remote_status["kind"]

    def send(req):
        kind = ready()
        post, reduce, tif = options.get()
        offset = req.offset.name
        if kind in ("ib", "binance_spot"):
            offset = "NONE"
        if kind == "binance_portfolio":
            if reduce is True and offset == "NONE":
                offset = "CLOSE"
            if (
                reduce is False
                and offset == "CLOSE"
                and gateway.remote_status.get("strategy", {}).get("reduce_only")
            ):
                raise ValueError("CLOSE_IMPLIES_REDUCE_ONLY")
            if tif == "GTX":
                post = True
            if tif is None:
                tif = {
                    "LIMIT": "GTX" if post else "GTC",
                    "FAK": "IOC",
                    "FOK": "FOK",
                    "MARKET": None,
                }[req.type.name]
        else:
            if post or reduce:
                raise ValueError("UNSUPPORTED_ORDER_OPTION")
            if tif is None:
                tif = "GTC" if kind == "binance_spot" else "DAY"
        sent = time()
        account = gateway.remote_status.get("trading_account")

        def track(oid, rejected=False):
            if record and oid and oid.startswith(name + "."):
                try:
                    record(oid, req, sent, account, rejected)
                except Exception:
                    # An observation failure must never turn a sent order into a retry.
                    logging.exception("委托记录失败 %s", oid)

        try:
            result = request(
                "send_order",
                name,
                dict(
                    vt_symbol=req.vt_symbol,
                    direction=req.direction.name,
                    offset=offset,
                    order_type=req.type.name,
                    volume=format(Decimal(str(req.volume)), "f"),
                    price=None
                    if req.type == OrderType.MARKET
                    else format(Decimal(str(req.price)), "f"),
                    time_in_force=tif,
                    post_only=post,
                    reduce_only=False if reduce is None else reduce,
                ),
            )
        except RuntimeError as exc:
            track(getattr(exc, "vt_orderid", None), getattr(exc, "rejected", False))
            raise
        if not result.get("vt_orderid", "").startswith(name + "."):
            raise RuntimeError("UNKNOWN 请核对委托和成交")
        track(result["vt_orderid"])
        return result["vt_orderid"]

    def send_order(
        vt_symbol,
        price,
        volume,
        direction,
        offset,
        order_type=OrderType.LIMIT,
        *,
        post_only=False,
        reduce_only=None,
        time_in_force=None,
    ):
        ready()
        contract = engine.get_contract(vt_symbol)
        if not contract or contract.gateway_name != name:
            raise ValueError("UNKNOWN_CONTRACT")
        token = options.set((post_only, reduce_only, time_in_force))
        try:
            return native(vt_symbol, price, volume, direction, offset, order_type)
        finally:
            options.reset(token)

    def cancel_order(vt_orderid):
        ready()
        order = engine.get_order(vt_orderid)
        if not order or order.gateway_name != name:
            raise ValueError("UNKNOWN_ORDER")
        return cancel(vt_orderid)

    def revoke(req):
        ready()
        request("cancel_order", name, {"vt_orderid": name + "." + req.orderid})

    local_active = engine.main_engine.get_all_active_orders
    local_contract = engine.main_engine.get_contract

    def active_orders():
        # QMT expires DAY orders without a terminal event. IB tracks open IDs separately.
        if gateway.remote_status.get("kind") not in ("qmt", "ib"):
            return local_active()
        ready()
        return [
            row
            for row in gateway.client.get_all_active_orders(timeout=7000)
            if row.gateway_name == name
        ]

    def contract_for(symbol):
        contract = local_contract(symbol)
        if contract is None and gateway.remote_status.get("kind") == "qmt":
            ready()
            contract = gateway.client.resolve_contract(name, symbol, timeout=15000)
        return contract

    engine.main_engine.get_all_active_orders = active_orders
    engine.main_engine.get_contract = contract_for
    gateway.send_order = send
    gateway.cancel_order = revoke
    engine.send_order = send_order
    engine.cancel_order = cancel_order
    engine.get_all_orders = engine.main_engine.get_all_orders
    engine.get_all_trades = engine.main_engine.get_all_trades
