"""Offline checks for the package and read-only boundary. No SSH or RPC."""

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
from production import admin
from strategy import main

for name in ("../x", "-foo", "a.b", "home", "system", "foo;id", "x" * 21, "A", ""):
    assert not admin.valid(name)
for i in range(10):
    assert admin.unit(f"watch_{i}") == f"strategy-run@watch_{i}.service"

for name in ("price", "spread"):
    folder = root / "examples" / name
    manifest = json.loads((folder / "manifest.json").read_text())
    source = (folder / "program.py").read_text()
    gate = manifest["gateway"]
    version = admin.validate(manifest, source, gate)
    assert admin.validate(manifest, source + "\n", gate) != version
    for info in [
        manifest | {"gateway": "another"},
        manifest | {"permissions": ["market.read", "trade"]},
        manifest | {"command": "ignored"},
        manifest | {"permissions": []},
    ]:
        try:
            admin.validate(info, source, gate)
        except ValueError:
            pass
        else:
            raise AssertionError(info)
    for action in ("install", "update", "remove"):
        args = ["strategy.py", action, "ovh", "my_instance"]
        if action != "remove":
            args.append(str(folder))
        expected = version if action != "remove" else "removed"
        with (
            patch.object(sys, "argv", args),
            patch(
                "subprocess.run",
                return_value=SimpleNamespace(
                    returncode=0, stdout=f"my_instance {expected}".encode()
                ),
            ) as ssh,
        ):
            main()
            assert ssh.call_args.args[0][-3:] == [
                "/etc/strategy-admin",
                action,
                "my_instance",
            ]
            data = ssh.call_args.kwargs["input"]
            if action == "remove":
                assert not data
            else:
                assert json.loads(data) == [manifest, source]
    engine = Mock()
    engine.quotes.return_value = [
        SimpleNamespace(last_price=10, bid_price_1=9, ask_price_1=11, vt_symbol="TEST")
    ]
    engine.get_all_accounts.return_value = [SimpleNamespace(balance=1.0, available=1.0)]
    namespace = {}
    exec(compile(source, "example", "exec"), namespace)
    namespace["run"](engine)
    assert engine.get_all_accounts.call_count == int(name == "price")
    assert engine.ui.call_args.kwargs["series"][0][1] == (
        [10] if name == "price" else [2]
    )
print("instance checks passed")
