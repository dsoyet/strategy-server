"""Root-owned registry. Never execute a strategy in the installer or control service."""

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path("/etc/strategy")
QUEUE = Path("/run/strategy-control")
LIMIT = 128 * 1024
SYSTEMCTL = "/run/current-system/sw/bin/systemctl"


def valid(slot):
    return bool(re.fullmatch("[a-z][a-z0-9_]{0,19}", slot)) and slot not in {
        "home",
        "history",
        "system",
    }


def validate(info, source, gateway):
    if not isinstance(info, dict):
        raise ValueError("manifest fields")
    required = {"name", "gateway", "permissions"}
    if (
        ("symbol" in info) == ("symbols" in info)
        or not required <= info.keys()
        or info.keys()
        - required
        - {"symbol", "symbols", "stale_seconds", "account", "rules"}
    ):
        raise ValueError("manifest fields")
    if not isinstance(info["name"], str) or not 1 <= len(info["name"].strip()) <= 40:
        raise ValueError("name")
    symbols = info.get("symbols", [info.get("symbol")])
    if (
        info["gateway"] != gateway
        or not isinstance(symbols, list)
        or not symbols
        or not all(
            isinstance(s, str) and re.fullmatch(r"[A-Za-z0-9_-]+\.[A-Z0-9]+", s)
            for s in symbols
        )
        or len(symbols) != len(set(symbols))
    ):
        raise ValueError("gateway/symbol")
    ttl = info.get("stale_seconds", {})
    if (
        not isinstance(ttl, dict)
        or not ttl.keys() <= set(symbols)
        or not all(type(n) is int and n > 0 for n in ttl.values())
    ):
        raise ValueError("stale_seconds")
    rights = info["permissions"]
    allowed = {
        "market.read",
        "account.read",
        "position.read",
        "order.read",
        "trade.read",
        "submit",
        "cancel",
    }
    if (
        not isinstance(rights, list)
        or "market.read" not in rights
        or not set(rights) <= allowed
        or len(set(rights)) != len(rights)
    ):
        raise ValueError("permissions")
    if (
        "account" in info
        or "rules" in info
        or set(rights) - {"market.read", "account.read"}
    ):
        if (
            not isinstance(info.get("account"), str)
            or not info["account"]
            or not isinstance(info.get("rules", {}), dict)
        ):
            raise ValueError("account")
        rules = info.get("rules", {})
        if (
            not rules.keys() <= set(symbols)
            or bool(rules) != ("submit" in rights)
            or ("cancel" in rights and not rules)
        ):
            raise ValueError("rules")
    if not isinstance(source, str) or not source.strip():
        raise ValueError("source")
    return hashlib.sha256(
        json.dumps([info, source], sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def unit(slot):
    if not valid(slot):
        raise ValueError("instance id")
    return f"strategy-run@{slot}.service"


def deploy(op, slot, gateway, payload):
    service = unit(slot)
    entry = ROOT / slot
    if (op == "install") == entry.is_symlink():
        raise ValueError(
            "instance already exists" if op == "install" else "instance missing"
        )
    status = subprocess.check_output(
        [SYSTEMCTL, "show", "-P", "ActiveState", service], text=True
    ).strip()
    if status not in ("inactive", "failed"):
        raise ValueError("stop the instance first")
    if op == "remove":
        entry.unlink()
        return "removed"
    info, source = json.loads(payload)
    version = validate(info, source, gateway)
    releases = ROOT / ".versions" / slot
    releases.mkdir(parents=True, exist_ok=True)
    target = Path(tempfile.mkdtemp(dir=releases, prefix=version[:12] + "_"))
    for name, content in (
        ("manifest.json", json.dumps(dict(info, version=version))),
        ("program.py", source),
    ):
        path = target / name
        path.write_text(content, encoding="utf-8")
        path.chmod(0o444)
    import grp

    os.chown(target, 0, grp.getgrnam("strategy-view").gr_gid)
    target.chmod(0o750)
    link = ROOT / (".new-" + slot)
    link.unlink(missing_ok=True)
    link.symlink_to(target)
    link.replace(entry)
    return version


def drain():
    for file in QUEUE.iterdir():
        if file.is_dir() and not file.is_symlink():
            continue
        try:
            parts = file.name.split(".")
            if len(parts) != 3:
                continue
            op, slot, revision = parts
            if op not in ("start", "stop") or not valid(slot):
                continue
            entry = ROOT / slot
            if entry.is_symlink() and entry.readlink().name == revision:
                subprocess.run([SYSTEMCTL, op, unit(slot)], check=False)
        finally:
            file.unlink(missing_ok=True)


if __name__ == "__main__":
    import fcntl

    with open("/run/strategy-admin.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if sys.argv[1:] == ["drain"]:
            drain()
        else:
            op, slot = sys.argv[1:]
            if op not in ("install", "update", "remove"):
                sys.exit("unsupported command")
            data = sys.stdin.buffer.read(LIMIT + 1)
            if len(data) > LIMIT:
                sys.exit("package too large")
            try:
                print(slot, deploy(op, slot, os.environ["GATE"], data))
            except (ValueError, TypeError) as exc:
                sys.exit(str(exc))
