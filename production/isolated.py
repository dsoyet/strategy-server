"""Trusted ScriptTrader side of the read-only JSON bridge."""

import json
from pathlib import Path
import subprocess
import sys
import time
import threading

LIMIT = 65536


def rows(data, width=None):
    return isinstance(data, list) and all(
        isinstance(row, list)
        and (width is None or len(row) == width)
        and all(type(v) in (str, int, float, type(None)) for v in row)
        for row in data
    )


def validate_ui(fields):
    for k, v in fields.items():
        if k in ("stage", "message"):
            ok = isinstance(v, str)
        elif k in ("steps", "window"):
            ok = isinstance(v, list) and all(isinstance(x, str) for x in v)
        elif k == "completed":
            ok = type(v) is int and v >= 0
        elif k == "metrics":
            ok = rows(v) and all(len(r) in (2, 3) for r in v)
        elif k == "series":
            ok = isinstance(v, list) and all(
                isinstance(r, list)
                and len(r) == 2
                and isinstance(r[0], str)
                and isinstance(r[1], list)
                and all(type(x) in (int, float, type(None)) for x in r[1])
                for r in v
            )
        elif k == "table":
            ok = v is None or (
                isinstance(v, list)
                and len(v) == 2
                and rows([v[0]])
                and rows(v[1], len(v[0]))
            )
        else:
            ok = False
        if not ok:
            raise ValueError("invalid UI field")
    json.dumps(fields, allow_nan=False)


def quote(tick):
    if tick:
        return dict(
            vt_symbol=tick.vt_symbol,
            datetime=tick.datetime.isoformat(),
            **{
                key: getattr(tick, key)
                for key in (
                    "last_price",
                    "volume",
                    "open_interest",
                    "bid_price_1",
                    "ask_price_1",
                    "bid_volume_1",
                    "ask_volume_1",
                )
            },
        )


def dispatch(api, method, arg):
    if method in ("read", "operation", "submit", "cancel"):
        if not hasattr(api, method):
            raise PermissionError("READ_ONLY")
        if method == "submit":
            key, order = arg
            return api.submit(key, **order)
        if method == "cancel":
            key, oid = arg
            return api.cancel(key, oid)
        return getattr(api, method)(arg)
    if method == "save_state":
        return api.save_state(arg)
    if method == "load_state" and arg is None:
        return api.load_state()
    if method == "clear_state" and arg is None:
        return api.clear_state()
    if method == "stop":
        return api.stopping.is_set()
    if method == "wait":
        return quote(api.wait_quote(arg))
    if method == "next":
        return quote(next(api.quotes(), None))
    if method == "tick":
        return quote(api.get_tick(arg))
    if method == "markets":
        return api.market_state()
    if method == "accounts":
        return [
            a
            if isinstance(a, dict)
            else dict(
                balance=a.balance,
                available=a.available,
                accountid=a.accountid,
                gateway_name=a.gateway_name,
            )
            for a in api.get_all_accounts()
        ]
    if method == "event" and isinstance(arg, str) and len(arg) <= 512:
        api.event(arg)
    elif method == "ui" and isinstance(arg, dict):
        validate_ui(arg)
        api.ui(**arg)
    else:
        raise PermissionError("READ_ONLY")


def run(api, source):
    child = subprocess.Popen(
        [
            sys.executable,
            "-I",
            "-S",
            "-B",
            "-u",
            str(Path(__file__).with_name("worker.py")),
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        cwd="/",
        env={},
    )

    def stop_on_timeout():
        while child.poll() is None:
            if api.stopping.wait(0.5):
                try:
                    child.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    child.kill()
                return

    threading.Thread(target=stop_on_timeout, daemon=True).start()
    with child:
        try:
            child.stdin.write(json.dumps(source).encode() + b"\n")
            child.stdin.flush()
            while line := child.stdout.readline(LIMIT + 1):
                if len(line) > LIMIT or not line.endswith(b"\n"):
                    raise ValueError("oversize message")
                method, arg = json.loads(line)
                try:
                    if method in ("ui", "event"):
                        time.sleep(0.05)
                    response = {"value": dispatch(api, method, arg)}
                except (RuntimeError, ValueError) as exc:
                    if method not in ("save_state", "load_state", "clear_state"):
                        raise
                    response = {
                        "state_error": str(exc),
                        "invalid": isinstance(exc, ValueError),
                    }
                except PermissionError as exc:
                    response = {"error": str(exc)}
                child.stdin.write(
                    json.dumps(response, allow_nan=False).encode() + b"\n"
                )
                child.stdin.flush()
            if child.wait(timeout=2) and not api.stopping.is_set():
                raise RuntimeError("worker failed")
        finally:
            if child.poll() is None:
                child.kill()
