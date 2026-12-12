"""Produce the review document from the installed, verified release."""

from hashlib import sha256
from pathlib import Path
import sys


def binding(manifest, instance, run, release):
    from trading_server import strategy_protocol
    from trading_server.strategy_protocol import digest

    production = Path(__file__).resolve().parent
    dependency = digest(
        [
            release,
            sys.version,
            sha256((production / "linux.lock").read_bytes()).hexdigest(),
            sha256(Path(strategy_protocol.__file__).read_bytes()).hexdigest(),
        ]
    )
    return dict(
        instance=instance,
        run=run,
        version=manifest["version"],
        dependencies=dependency,
        scope=dict(
            gateway=manifest["gateway"],
            account=manifest["account"],
            symbols=manifest.get("symbols", [manifest.get("symbol")]),
            permissions=manifest["permissions"],
            rules=manifest.get("rules", {}),
        ),
    )
