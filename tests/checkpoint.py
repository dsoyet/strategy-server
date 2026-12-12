"""Exercise real SQLite commits and the Web worker without connecting a gateway."""

import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from production.state import Checkpoint, reconcile


def expect(kind, function, *args):
    try:
        function(*args)
    except kind:
        return
    raise AssertionError(function)


def create(
    db, run="new", resume=None, instance="one", installation="install", version="source"
):
    return Checkpoint(
        db, threading.RLock(), instance, installation, version, run, resume
    )


if __name__ == "__main__" and len(sys.argv) > 1:
    db = sqlite3.connect(sys.argv[1], isolation_level=None)
    create(db, "killed").save_state({"peak": 42})
    print("committed", flush=True)
    time.sleep(30)
    sys.exit(1)


with TemporaryDirectory() as tmp:
    path = Path(tmp, "history.sqlite")
    db = sqlite3.connect(path, isolation_level=None)
    db.execute("create table events(at INTEGER,event TEXT)")
    a = create(db)
    assert a.load_state() is None
    a.save_state({"peak": 5, "samples": [1, 2]})
    a.load_state()["samples"].append(0)
    b = create(db, instance="two")
    assert b.load_state() is None
    b.save_state({})
    db.close()
    db = sqlite3.connect(path, isolation_level=None)
    assert create(db).load_state() is None
    a = create(db, "second", "install")
    assert a.load_state() == {"peak": 5, "samples": [1, 2]}
    for args in [
        ("other", "install", "source"),
        ("one", "new_install", "source"),
        ("one", "install", "edited"),
    ]:
        assert create(db, "other", None, *args).load_state() is None
        expect(RuntimeError, create, db, "other", args[1], *args)
    expect(RuntimeError, create, db, "other", "wrong")
    saved = {"x": "价" * 10920}
    a.save_state(saved)
    for invalid in [
        None,
        [],
        {"x": "价" * 10921},
        {1: 1},
        {"a": (1,)},
        {"a": float("nan")},
        {"a": float("inf")},
        {"x": set()},
    ]:
        expect(ValueError, a.save_state, invalid)
    db.execute("PRAGMA query_only=ON")
    expect(RuntimeError, a.save_state, {})
    expect(RuntimeError, a.clear_state)
    assert a.load_state() == saved
    db.close()
    with subprocess.Popen(
        [sys.executable, "-B", __file__, str(path)], stdout=subprocess.PIPE
    ) as p:
        try:
            assert p.stdout.readline().strip() == b"committed"
        finally:
            p.kill()
    db = sqlite3.connect(path, isolation_level=None)
    row = db.execute(
        "SELECT instance,installation,version,run,saved_at FROM strategy_state WHERE instance='one'"
    ).fetchone()
    assert row[:4] == ("one", "install", "source", "killed") and row[4] > 0
    a = create(db, "restart", "install")
    assert a.load_state() == {"peak": 42}
    a.clear_state()
    assert a.load_state() is None
    expect(RuntimeError, create, db, "other", "install")
    assert create(db, "other", "install", "two").load_state() == {}
    if sys.platform == "linux":
        from production.isolated import run

        a.stopping = threading.Event()
        run(
            a,
            """
def run(engine):
    assert engine.load_state() is None
    value={"x":"价"*10920}
    assert engine.save_state(value) is None
    for bad in [[],{"a":float('nan')},{"a":(0,)},{1:1},{"x":"价"*10921}]:
        try:
            engine.save_state(bad)
        except ValueError:
            continue
        raise AssertionError()
    assert engine.load_state()==value
    assert engine.clear_state() is None and engine.load_state() is None
    engine.save_state({"peak":9})
""",
        )
        assert a.load_state() == {"peak": 9}
        db.execute("PRAGMA query_only=ON")
        run(
            a,
            """
def run(engine):
    try:
        engine.save_state({})
    except RuntimeError:
        assert engine.load_state()=={"peak":9}
        return
    raise AssertionError()
""",
        )
        print("isolated worker passed")
    db.close()

api = SimpleNamespace()
client = Mock()
data = dict(positions=1, trades=2, active_orders=0, unsettled=0)
for field in ("unsettled", "active_orders"):
    client.call.return_value = data | {field: 1}
    expect(PermissionError, reconcile, api, client, "previous", Mock())
client.call.return_value = data
reconcile(api, client, "previous", Mock())
for table in ("positions", "orders", "trades"):
    expect(PermissionError, api.submit)
    expect(PermissionError, api.cancel)
    api.read(table)
client.submit.assert_not_called()
client.cancel.assert_not_called()
assert api.submit() == client.submit.return_value
print("checkpoint isolation, durability, failure and reconciliation passed")
