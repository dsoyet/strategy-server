"""Loopback mTLS to Trading Server's actual QMT validators. No broker SDK or settings."""

from contextlib import closing
import os
import threading
import subprocess
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from time import time, monotonic
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
TRADE = ROOT.parent / "trading-server"
sys.path[:0] = [
    str(ROOT),
    str(ROOT / ".venv/api"),
    str(ROOT / ".venv/script"),
    str(TRADE / "src"),
    str(TRADE / "tests"),
    str(ROOT.parent / "mcp/servers/trading/src"),
]


sys.path.append(str(ROOT / ".venv/linux"))


def test(folder):
    from trading_server.bootstrap import prepare

    prepare(folder)
    from vnpy.event import EventEngine
    from vnpy.trader.engine import MainEngine
    from vnpy_scripttrader import ScriptTraderApp
    from trading_server.qmt import QmtGateway
    from trading_server.executions import ExecutionJournal
    from trading_server.strategy_protocol import StrategyClient
    from trading_server.strategy_orders import StrategyOrders
    from reviewer import Reviewer
    from trading_server.strategy_rpc import StrategyListener
    from trading_mcp.phase1_guard import TradingGuard
    from test_strategy_transport import certificates
    from production.review import binding
    from production.admin import validate

    name = "CN_TEST"
    account = "fixture"
    symbol = "600000.SSE"
    gate = QmtGateway(EventEngine(), name)
    gate.account_id = gate.source_account = account
    gate.account = object()
    gate.journal = ExecutionJournal(folder / "journal.sqlite", name)
    gate.market_online = True
    gate.contracts["600000.SH"] = SimpleNamespace(gateway_name=name, pricetick=0.01)
    gate.last_confirmed = monotonic()
    gate.trading_enabled = True
    gate.trader = Mock()
    row = SimpleNamespace(
        m_strAccountID=account,
        order_sysid="42",
        stock_code="600000.SH",
        offset_flag=48,
        order_status=50,
        price_type=11,
        price=10,
        order_volume=100,
        traded_volume=0,
        order_time=None,
    )

    def send(*args, order_remark, **kwargs):
        row.order_remark = order_remark
        gate.receive_order(row, pushed=True)
        return 42

    def cancel(*args):
        row.order_status = 54
        gate.receive_order(row, pushed=True)
        return 0

    gate.trader.order_stock.side_effect = send
    gate.trader.cancel_order_stock_sysid.side_effect = cancel
    gate.snapshots = SimpleNamespace(
        view=lambda *args: {
            "state": "live",
            "items": [dict(accountid=account, available=2000, gateway_name=name)],
        }
    )
    main = SimpleNamespace(
        gateways={name: gate},
        get_all_contracts=lambda: [
            SimpleNamespace(gateway_name=name, vt_symbol=symbol)
        ],
        send_order=lambda req, n: gate.send_order(req),
        cancel_order=lambda req, n: gate.cancel_order(req),
    )
    status = dict(
        account_initialized=True,
        orders_initialized=True,
        trades_initialized=True,
        authenticated=True,
        state="READY",
        trading_ready=True,
        trading_account=account,
    )
    policy = dict(
        transaction_key_file=folder / "fixture.key",
        trading_subject="test",
        stop_file=folder / "stop",
    )
    policy["transaction_key_file"].write_bytes(os.urandom(32))
    runtime = main.runtime = SimpleNamespace(
        root=folder,
        entry=lambda n: {"kind": "qmt"},
        snapshot=lambda: dict(gateways={name: status}),
        instance_id="mock",
        main=main,
        cfg=dict(transactional_rpc=policy),
        status=SimpleNamespace(snapshot=lambda: {name: status}),
        snapshots=gate.snapshots,
        policy=SimpleNamespace(allow_trading=True),
    )
    guard = TradingGuard(main, policy, folder / "mcp.sqlite")
    runtime.rpc = SimpleNamespace(
        transaction_guard=guard,
        read_on_event_thread=lambda f: f(),
        table_rows=lambda table, n: gate.execution_view(table),
    )
    peer = certificates(folder)
    cfg = dict(
        host="127.0.0.1",
        port=0,
        cert=str(folder / "localhost.crt"),
        key=str(folder / "localhost.key"),
        ca=str(folder / "authority.crt"),
        enabled=True,
        audience="cn-test",
        runner_peer=peer,
        review_subject="owner",
        web_review=True,
    )
    listener = StrategyListener(runtime, cfg)
    script_engine = MainEngine()
    try:
        worker = dict(
            cfg,
            port=listener.server.server_address[1],
            server_name="localhost",
            cert=str(folder / "worker.crt"),
            key=str(folder / "worker.key"),
        )
        program = """def run(engine):
    args=dict(vt_symbol='600000.SSE',direction='LONG',offset='OPEN',order_type='LIMIT',price='10',volume='100',time_in_force='DAY')
    first=engine.submit('alpha',**args)
    assert first['state']=='ACCEPTED',first
    assert engine.submit('alpha',**args)==first
    assert len(engine.read('orders')['items'])==1
    engine.event('partial')
    assert engine.operation('alpha')['state']=='PARTIALLY_FILLED'
    assert engine.cancel('beta',first['vt_orderid'])['state']=='CANCELLED'
    engine.event('done')
"""
        (folder / "program.py").write_text(program)
        sys.path.insert(0, str(folder))
        manifest = dict(
            name="isolated",
            gateway=name,
            account=account,
            symbols=[symbol],
            permissions=["market.read", "order.read", "submit", "cancel"],
            rules={
                symbol: dict(
                    sides=["LONG:OPEN"],
                    types=["LIMIT"],
                    max_volume="100",
                    max_total_volume="100",
                    limit_range=["9", "11"],
                )
            },
        )
        metadata = manifest.copy()
        program = "STRATEGY=" + repr(metadata) + "\n" + program
        (folder / "program.py").write_text(program)
        manifest["version"] = validate(manifest, program, name)
        client = StrategyClient(worker, binding(manifest, "case", uuid4().hex, "test"))
        orders = StrategyOrders(runtime, cfg)
        reviewer = Reviewer(orders)

        def register(c, src=program):
            c.call(
                "register", review=c.review, metadata=metadata, source=src, resume=False
            )

        def rejected(c, code):
            try:
                c.call("check")
            except PermissionError as e:
                assert str(e) == code, e
                return
            raise AssertionError("grant")

        try:
            register(client, program + "# changed")
            raise AssertionError("changed")
        except PermissionError as exc:
            assert str(exc) == "SOURCE_CHANGED", exc
        register(client)
        rejected(client, "NO_GRANT")
        for bad in [
            dict(sub="other"),
            dict(aud="other"),
            dict(auth_time=int(time()) - 600),
            dict(amr=["pwd"]),
            dict(nonce="bad"),
            dict(failure=True),
        ]:
            reviewer.open(client, **bad)
        reviewer.open(client)
        assert reviewer.send("approve", origin="https://manager.invalid") == 403
        assert reviewer.send("approve", "0") == 403
        rejected(client, "NO_GRANT")
        reviewer.open(client)
        assert reviewer.send("approve") == 200
        assert reviewer.send("approve") == 403
        assert 1490 < client.call("check")["expires"] - time() <= 1500
        del reviewer
        reviewer = Reviewer(orders)
        for _ in range(2):
            subprocess.run(
                [
                    sys.executable,
                    "-B",
                    "-c",
                    "from production import server;server.db.close()",
                ],
                env=os.environ
                | dict(
                    PYTHONPATH=os.pathsep.join(sys.path),
                    GATE=name,
                    REVISION="fixture",
                    SITE="local.invalid",
                    ISSUER="https://issuer.invalid",
                ),
                check=True,
                timeout=15,
            )
            assert client.call("check")["ok"]

        # Independent journal and audience. Losing a region must not revoke the other.
        second_dir = folder / "second"
        second_dir.mkdir()
        remote = SimpleNamespace(**(vars(runtime) | {"root": second_dir}))
        secondary = cfg | {"audience": "second"}
        other_listener = StrategyListener(remote, secondary)
        try:
            other_worker = worker | {
                "port": other_listener.server.server_address[1],
                "audience": "second",
            }
            regional = StrategyClient(
                other_worker, binding(manifest, "case", uuid4().hex, "test")
            )
            register(regional)
            web2 = Reviewer(StrategyOrders(remote, secondary))
            if "--browser" in sys.argv:
                from review_browser import browser_flow

                browser_flow(web2, regional)
            else:
                web2.open(regional)
                assert web2.send("approve", "15") == 200
                assert regional.call("check")["ok"]
                web2.open(regional)
                assert web2.send("revoke") == 200
            rejected(regional, "REVOKED")
            assert client.call("check")["ok"]
        finally:
            other_listener.close()
        try:
            regional.call("check")
            raise AssertionError("unreachable region")
        except OSError:
            pass
        assert client.call("check")["ok"]
        print("independent regional revocation and network failure passed")

        def observed(msg):
            if msg == "partial":
                partial()
            elif msg == "done":
                engine.observer.done = True

        def partial():
            row.order_status = 55
            row.traded_volume = 40
            gate.receive_order(row, pushed=True)

        engine = script_engine.add_app(ScriptTraderApp)
        engine.observer = SimpleNamespace(
            submit=client.submit,
            cancel=client.cancel,
            read=client.read,
            operation=client.operation,
            event=observed,
            stopping=threading.Event(),
            done=False,
        )
        if sys.platform == "linux":
            engine.observer.isolated_source = program
        engine.start_strategy(str(ROOT / "production/bridge.py"))
        engine.strategy_thread.join(15)
        assert engine.observer.done
        engine.stop_strategy()
        gate.trader.order_stock.assert_called_once()
        gate.trader.cancel_order_stock_sysid.assert_called_once()
        reviewer.open(client)
        assert reviewer.send("revoke") == 200
        other = StrategyClient(worker, binding(manifest, "case", uuid4().hex, "test"))
        register(other)
        rejected(other, "NO_GRANT")
        reviewer.open(other)
        assert reviewer.send("deny") == 200
        rejected(other, "DENIED")
        stopped = StrategyClient(worker, binding(manifest, "case", uuid4().hex, "test"))
        register(stopped)
        reviewer.open(stopped)
        stopped.call("retire")
        assert reviewer.send("approve") == 403
        expiring = StrategyClient(
            worker, binding(manifest, "case", uuid4().hex, "test")
        )
        register(expiring)
        reviewer.open(expiring)
        assert reviewer.send("approve", "1") == 200
        with closing(orders.connect()) as db, db:
            db.execute(
                "UPDATE strategy_grants SET expires=0 WHERE run=?", (expiring.run,)
            )
        rejected(expiring, "EXPIRED")
        print(
            "OIDC + PKCE, fresh MFA, scope, denial, single use, restart and revoke passed"
        )
        try:
            client.call("check")
            raise AssertionError("not revoked")
        except PermissionError as exc:
            assert str(exc) == "REVOKED"
        with closing(guard.db()) as db:
            assert db.execute("SELECT count(*) FROM operations").fetchone()[0] == 0
        print(
            "QMT fixture: ScriptTrader, mTLS, native rules, idempotency, partial, owned cancel, revoke passed"
        )
    finally:
        listener.close()
        script_engine.close()
        from vnpy.trader.logger import logger

        logger.remove()


if __name__ == "__main__":
    with TemporaryDirectory() as folder:
        try:
            test(Path(folder))
        finally:
            os.chdir(ROOT)
