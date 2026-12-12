"""Dedicated service health verification. No strategy code, broker keys or trade calls."""

import os
from pathlib import Path
import pwd
import sys
from trading_server.strategy_identity import probe, serve

host = os.environ["RPC_HOST"]
local = host == "127.0.0.1"
cfg = dict(
    audience="sin-identity" if local else "sha-identity", instance="channel_probe"
)
if local:
    cfg.update(
        socket="/run/strategy-identity/peer.sock",
        server_uid=pwd.getpwnam("strategy-identity").pw_uid,
    )
else:
    creds = Path(os.environ["CREDENTIALS_DIRECTORY"])
    cfg.update(
        host=host,
        port=4198,
        server_name="strategy-channel.internal",
        ca=str(creds / "authority.crt"),
        cert=str(creds / "leaf.crt"),
        key=str(creds / "identity.key"),
    )

if sys.argv[1] == "serve" and local:
    cfg.update(rpc=host, gateway=os.environ["GATE"])
    serve(cfg, persistent=True)
elif sys.argv[1] == "probe":
    sys.argv.append(cfg["instance"])
    probe(cfg)
else:
    raise SystemExit(2)
