"""One private checkpoint per slot, written by the trusted runner only."""

import json
import sqlite3


LIMIT = 32 * 1024


def encode_state(value):
    if not isinstance(value, dict):
        raise ValueError("state must be a dictionary")
    try:
        raw = json.dumps(
            value, ensure_ascii=False, allow_nan=False, separators=(",", ":")
        )
        # Reject implicit conversion of non-string keys, tuples and invalid unicode.
        if len(raw.encode("utf-8")) > LIMIT or json.loads(raw) != value:
            raise ValueError()
    except (ValueError, TypeError, RecursionError, OverflowError):
        raise ValueError("expected JSON dictionary up to 32 KiB") from None
    return raw


class Checkpoint:
    def __init__(self, db, lock, instance, installation, version, run, resume=None):
        self.db = db
        self.lock = lock
        self.identity = instance, installation, version
        self.run = run
        if db.isolation_level is not None or db.in_transaction:
            raise RuntimeError("checkpoint requires SQLite autocommit")
        db.execute("PRAGMA synchronous=FULL")
        db.execute("""CREATE TABLE IF NOT EXISTS strategy_state(
            instance TEXT PRIMARY KEY, installation TEXT NOT NULL, version TEXT NOT NULL,
            run TEXT NOT NULL, saved_at INTEGER NOT NULL, payload TEXT NOT NULL)""")
        row = self.current()
        self.saved_run = row[0] if row else None
        if resume is not None and (not row or resume != installation):
            raise RuntimeError("incompatible or missing checkpoint")
        self.visible = bool(resume)

    def current(self):
        return self.db.execute(
            "SELECT run,payload FROM strategy_state WHERE instance=? AND installation=? AND version=?",
            self.identity,
        ).fetchone()

    def save_state(self, state):
        raw = encode_state(state)
        with self.lock:
            try:
                # One SQLite statement, synchronous FULL, no transaction shared with events.
                self.db.execute(
                    "INSERT OR REPLACE INTO strategy_state VALUES(?,?,?,?,unixepoch(),?)",
                    (*self.identity, self.run, raw),
                )
            except sqlite3.Error as exc:
                raise RuntimeError("state commit failed") from exc
            self.saved_run = self.run
            self.visible = True

    def load_state(self):
        with self.lock:
            if not self.visible:
                return None
            try:
                row = self.current()
                if not row or row[0] != self.saved_run:
                    raise RuntimeError("checkpoint changed")
                value = json.loads(row[1])
                encode_state(value)
                return value
            except (sqlite3.Error, ValueError, TypeError, RecursionError) as exc:
                raise RuntimeError("state read failed") from exc

    def clear_state(self):
        with self.lock:
            try:
                self.db.execute(
                    "DELETE FROM strategy_state WHERE instance=? AND installation=? AND version=?",
                    self.identity,
                )
            except sqlite3.Error as exc:
                raise RuntimeError("state clear failed") from exc
            self.visible = False
            self.saved_run = None


def reconcile(observer, client, previous_run, event):
    result = client.call("reconcile", previous_run=previous_run)
    event(
        f"恢复核对 · 持仓 {result['positions']} · 活动委托 {result['active_orders']} · 成交 {result['trades']} · 待核意图 {result['unsettled']}"
    )
    if result["unsettled"] or result["active_orders"]:
        raise PermissionError("RECOVERY_REQUIRES_REVIEW")
    # Demand explicit use of authoritative snapshots by the resumed program.
    missing = {"positions", "orders", "trades"}

    def read(table):
        response = client.read(table)
        missing.discard(table)
        return response

    def checked(method):
        def invoke(*args, **kwargs):
            if missing:
                raise PermissionError("RECOVERY_READ_REQUIRED")
            return method(*args, **kwargs)

        return invoke

    observer.read = read
    observer.submit = checked(client.submit)
    observer.cancel = checked(client.cancel)
