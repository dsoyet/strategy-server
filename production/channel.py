"""Regional Strategy v1 channel. systemd gives each service only its own role."""

import os


def config():
    if os.environ["REGION"] == "sin":
        import pwd

        return dict(
            socket="/run/strategy-v1/trading.sock",
            server_uid=pwd.getpwnam("trading-server").pw_uid,
            audience="sin",
        )
    if os.environ["REGION"] != "sha":
        raise PermissionError("REGION")
    return dict(host=os.environ["RPC_HOST"], port=4199, audience="sha")


def decide(fields):
    from trading_server.strategy_protocol import decision

    decision(config(), fields)
