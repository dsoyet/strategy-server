"""Independent, trading-disabled Trading Server fixture. Ctrl+C or terminate to stop."""

import json
import os
import socket
import time
from datetime import UTC, datetime
from math import sin

from common import DATA, GATE, SYMBOL


def main():
    from filelock import FileLock
    from trading_server.config import load
    from trading_server.service import Runtime

    home = DATA / "feed"
    home.mkdir(exist_ok=True)
    with FileLock(str(home / "feed.lock"), timeout=0):
        info = DATA / "mock.json"
        if not info.exists():
            with socket.socket() as a, socket.socket() as b:
                for sock in (a, b):
                    sock.bind(("127.0.0.1", 0))
                rpc = {
                    k: f"tcp://127.0.0.1:{s.getsockname()[1]}"
                    for k, s in zip(("rep", "pub"), (a, b))
                }
            tmp = home / "new.json"
            tmp.write_text(json.dumps(rpc))
            tmp.replace(info)
        from common import endpoints

        endpoints()
        paper = bool(os.getenv("PAPER_CONTROL"))
        (home / "settings.json").write_text(json.dumps({"empty": paper}))
        path = home / "config.json"
        path.write_text(
            json.dumps(
                {
                    "runtime": "server",
                    "allow_trading": False,
                    "allow_connections": True,
                    "rpc": json.loads(info.read_text()),
                    "market_data": {"idle_seconds": 8},
                    "gateways": [
                        {
                            "name": GATE,
                            "kind": "mock",
                            "enabled": True,
                            "auto_connect": True,
                            "setting_file": "settings.json",
                        }
                    ],
                }
            )
        )
        runtime = Runtime(load(path))
        try:
            from vnpy.trader.constant import Exchange
            from vnpy.trader.object import TickData

            gate = runtime.main.gateways[GATE]
            gate.unsubscribe = lambda req: None
            if paper:
                from authorization import PATH, control, inspect_run
                from trading_server.strategy_sim import PaperDesk

                desk = PaperDesk(runtime, PATH, control(), inspect_run)
            while not (home / "quit").exists():
                with runtime.mutex:
                    active = (GATE, SYMBOL) in runtime.market_leases.upstream
                    stats = [
                        len(runtime.market_leases.leases),
                        len(gate.subscriptions),
                        len(gate.requests),
                        len(gate.cancels),
                    ]
                if active and not (home / "pause").exists():
                    t = time.time()
                    gate.on_tick(
                        TickData(
                            gateway_name=GATE,
                            symbol=SYMBOL.split(".")[0],
                            exchange=Exchange.LOCAL,
                            datetime=datetime.now(UTC),
                            last_price=round(100 + sin(t / 6) * 2 + sin(t / 2), 2),
                        )
                    )
                print(json.dumps(stats), flush=True)
                if paper:
                    for _ in range(5):
                        desk.pump()
                        time.sleep(0.2)
                else:
                    time.sleep(1)
        finally:
            runtime.close()
            (home / "quit").unlink(missing_ok=True)


if __name__ == "__main__":
    main()
