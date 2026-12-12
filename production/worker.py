"""Isolated CPython child. Run with -I -S, empty environment and JSON pipes."""

from _thread import TIMEOUT_MAX
import collections
import ctypes as c
import datetime
import decimal
import errno
import json
import math
import os
import resource
import statistics
import struct
import sys
import time
from types import SimpleNamespace


def isolate():
    # Linux x86-64. Landlock permits reading the standard library only.
    if sys.platform != "linux" or os.uname().machine != "x86_64":
        raise RuntimeError("unsupported sandbox")
    libc = c.CDLL(None, use_errno=True)

    def check(value):
        if value < 0:
            raise OSError(c.get_errno(), "sandbox unavailable")
        return value

    check(libc.prctl(38, 1, 0, 0, 0))  # no_new_privs
    if check(libc.syscall(444, 0, 0, 1)) < 3:
        raise RuntimeError("Landlock ABI 3 required")
    mask = c.c_uint64((1 << 15) - 1)
    rules = check(libc.syscall(444, c.byref(mask), 8, 0))
    lib = os.open(sys._stdlib_dir, os.O_PATH | os.O_DIRECTORY)
    rule = struct.pack("=Qi", 4 | 8, lib)
    check(libc.syscall(445, rules, 1, rule, 0))
    check(libc.syscall(446, rules, 0))
    os.close(lib)
    os.close(rules)
    resource.setrlimit(resource.RLIMIT_NOFILE, (24, 24))
    resource.setrlimit(resource.RLIMIT_AS, (256 << 20, 256 << 20))

    # Classic BPF: reject other ABIs, allow basic interpreter calls only.
    # No network, process creation, signals to peers, exec, namespace or ptrace.
    class Program(c.Structure):
        _fields_ = [("length", c.c_ushort), ("filter", c.c_void_p)]

    ops = [(32, 0, 0, 4), (21, 1, 0, 0xC000003E), (6, 0, 0, 0x80000000), (32, 0, 0, 0)]
    for nr in (
        0,
        1,
        3,
        5,
        8,
        9,
        10,
        11,
        12,
        13,
        14,
        15,
        17,
        24,
        25,
        28,
        35,
        39,
        60,
        96,
        186,
        202,
        217,
        228,
        230,
        231,
        257,
        262,
        318,
    ):
        ops.extend([(21, 0, 1, nr), (6, 0, 0, 0x7FFF0000)])
    ops.append((6, 0, 0, 0x50000 | errno.EPERM))
    code = c.create_string_buffer(b"".join(struct.pack("HBBI", *op) for op in ops))
    program = Program(len(ops), c.addressof(code))
    check(libc.prctl(22, 2, c.byref(program), 0, 0))


def call(method, arg=None):
    if method == "save_state":
        try:
            message = json.dumps(
                [method, arg],
                allow_nan=False,
                ensure_ascii=False,
                separators=(",", ":"),
            )
            if len(message.encode("utf-8")) >= 65536 or json.loads(message)[1] != arg:
                raise ValueError()
        except (ValueError, TypeError, RecursionError, OverflowError):
            raise ValueError("expected JSON dictionary up to 32 KiB") from None
        wire.write(message + "\n")
    else:
        wire.write(json.dumps([method, arg], allow_nan=False) + "\n")
    wire.flush()
    response = json.loads(sys.stdin.readline())
    if "state_error" in response:
        error = ValueError if response["invalid"] else RuntimeError
        raise error(response["state_error"])
    if "error" in response:
        raise PermissionError(response["error"])
    return response["value"]


def tick(row):
    if row:
        row["datetime"] = datetime.datetime.fromisoformat(row["datetime"])
        return SimpleNamespace(**row)


class Observer:
    def read(self, table):
        return call("read", table)

    def operation(self, request_id):
        return call("operation", request_id)

    def submit(self, request_id, **order):
        return call("submit", [request_id, order])

    def cancel(self, request_id, vt_orderid):
        return call("cancel", [request_id, vt_orderid])

    def save_state(self, state):
        return call("save_state", state)

    def load_state(self):
        return call("load_state")

    def clear_state(self):
        return call("clear_state")

    def quotes(self):
        while row := call("next"):
            yield tick(row)

    def wait_quote(self, timeout=1.0):
        if type(timeout) not in (int, float) or not 0 <= timeout <= TIMEOUT_MAX:
            raise ValueError("invalid quote timeout")
        return tick(call("wait", timeout))

    def get_tick(self, symbol):
        return tick(call("tick", symbol))

    def market_state(self):
        return call("markets")

    def get_all_accounts(self):
        return tuple(SimpleNamespace(**a) for a in call("accounts"))

    def ui(self, **fields):
        call("ui", fields)

    def event(self, text):
        call("event", text)

    def is_set(self):
        return call("stop")

    @property
    def stopping(self):
        return self


if __name__ == "__main__":
    isolate()
    wire, sys.stdout = sys.stdout, sys.stderr
    namespace = {"__name__": "program"}
    try:
        exec(compile(json.loads(sys.stdin.readline()), "program.py", "exec"), namespace)
        namespace["run"](Observer())
    except BaseException as exc:
        tb = exc.__traceback__
        while tb.tb_next:
            tb = tb.tb_next
        call("event", f"策略异常 {type(exc).__name__} L{tb.tb_lineno}")
        raise
