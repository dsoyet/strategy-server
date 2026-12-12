"""Root-owned registry. Never execute a strategy in the installer or control service."""

import ast
import stat
import time
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path("/etc/strategy")
QUEUE = Path("/run/strategy-control/inbox")
START = Path("/run/strategy-start")
LIMIT = 128 * 1024
SYSTEMCTL = "/run/current-system/sw/bin/systemctl"


def valid(slot):
    return bool(re.fullmatch("[a-z][a-z0-9_]{0,19}", slot)) and slot not in {
        "home",
        "history",
        "system",
        "channel_probe",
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


CATALOG = Path("/run/strategy-discovery/catalog.json")


def catalog():
    try:
        result = json.loads(CATALOG.read_bytes())
        if (
            0 <= time.time() - result["at"] < 600
            and result["gateway"] == os.environ["GATE"]
        ):
            return result
    except (OSError, ValueError, KeyError):
        pass
    raise ValueError("合约目录暂不可用，请稍后重试")


def validate_scope(info, caps):
    from decimal import Decimal

    def amount(value):
        if (
            not isinstance(value, str)
            or not re.fullmatch(r"[0-9]{1,16}(?:\.[0-9]{1,12})?", value)
            or Decimal(value) <= 0
        ):
            raise ValueError("数量和价格必须使用正十进制字符串")
        return Decimal(value)

    policy = caps.get("declaration") or {}
    if (
        not info.get("account")
        or info["account"] != policy.get("account")
        or caps.get("state") != "READY"
    ):
        raise ValueError("交易账户不可核实")
    if not re.fullmatch("[A-Za-z0-9_.:-]{1,128}", info["account"]):
        raise ValueError("交易账户标识")
    for rule in info.get("rules", {}).values():
        if not isinstance(rule, dict) or set(rule) != {
            "types",
            "sides",
            "max_volume",
            "max_total_volume",
            "limit_range",
        }:
            raise ValueError("请完整声明交易风险范围")
        for key in ("types", "sides"):
            values = rule[key]
            if (
                not isinstance(values, list)
                or not values
                or len(set(values)) != len(values)
                or not set(values) <= set(policy[key])
            ):
                raise ValueError("不支持的方向或委托类型")
        if amount(rule["max_volume"]) > amount(rule["max_total_volume"]):
            raise ValueError("单笔数量超过累计上限")
        limits = rule["limit_range"]
        if "LIMIT" in rule["types"]:
            if (
                not isinstance(limits, list)
                or len(limits) != 2
                or amount(limits[0]) > amount(limits[1])
            ):
                raise ValueError("限价范围无效")
        elif limits is not None:
            raise ValueError("市价单不能保证成交价格")


def parse(source, caps):
    if not isinstance(source, str) or len(source.encode()) > LIMIT:
        raise ValueError("源码过长")
    tree = ast.parse(source, filename="program.py")
    compile(tree, "program.py", "exec")
    meta = [
        s
        for s in tree.body
        if isinstance(s, ast.Assign)
        and len(s.targets) == 1
        and isinstance(s.targets[0], ast.Name)
        and s.targets[0].id == "STRATEGY"
    ]
    entries = [
        s for s in tree.body if isinstance(s, ast.FunctionDef) and s.name == "run"
    ]
    if len(meta) != 1 or not isinstance(meta[0].value, ast.Dict):
        raise ValueError("请声明唯一的 STRATEGY 字典")
    if (
        len(entries) != 1
        or len(entries[0].args.args) != 1
        or entries[0].args.kwonlyargs
        or entries[0].args.posonlyargs
    ):
        raise ValueError("需要 def run(engine)")
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Name)
            and node.id == "STRATEGY"
            and isinstance(node.ctx, ast.Store)
            and node is not meta[0].targets[0]
        ):
            raise ValueError("重复声明 STRATEGY")
    for node in ast.walk(meta[0].value):
        if isinstance(node, ast.Dict):
            keys = [ast.literal_eval(k) for k in node.keys]
            if not all(isinstance(k, str) for k in keys) or len(set(keys)) != len(keys):
                raise ValueError("元数据包含非法或重复字段")
    info = ast.literal_eval(meta[0].value)
    if len(info) != len(meta[0].value.keys):
        raise ValueError("元数据包含重复字段")
    if "gateways" in caps:
        name = info.get("gateway")
        if not isinstance(name, str) or name not in caps["gateways"]:
            raise ValueError("当前区域不支持该网关")
        caps = caps["gateways"][name]
    validate(info, source, caps["gateway"])
    if (
        set(info["permissions"]) - {"market.read", "account.read"}
        or "account" in info
        or "rules" in info
    ):
        validate_scope(info, caps)
    if not set(info.get("symbols", [info.get("symbol")])) <= set(caps["symbols"]):
        raise ValueError("存在当前区域合约目录中没有的合约")
    return info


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
    if isinstance(info, dict) and info.get("gateway") != gateway:
        gateway = catalog()["gateways"][info["gateway"]]["gateway"]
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


def save_source(file, slot, revision):
    # The Manager can request a source update, never select a target path or executable.
    fd = os.open(file, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return
        source = f.read(LIMIT + 1).decode("utf8")
    entry = ROOT / slot
    if revision != "create" and (
        not entry.is_symlink() or entry.readlink().name != revision
    ):
        return
    info = parse(source, catalog())
    deploy(
        "install" if revision == "create" else "update",
        slot,
        info["gateway"],
        json.dumps([info, source]),
    )


def drain():
    for file in QUEUE.iterdir():
        if file.is_dir() and not file.is_symlink():
            continue
        try:
            parts = file.name.split(".")
            if len(parts) != 3:
                continue
            op, slot, revision = parts
            if op == "save" and valid(slot):
                try:
                    save_source(file, slot, revision)
                except Exception as exc:
                    print("save rejected", type(exc).__name__)
                continue
            if op not in ("start", "resume", "stop") or not valid(slot):
                continue
            entry = ROOT / slot
            if entry.is_symlink() and entry.readlink().name == revision:
                if op == "stop":
                    subprocess.run([SYSTEMCTL, "stop", unit(slot)], check=False)
                    continue
                launch = START / slot
                launch.unlink(missing_ok=True)
                try:
                    if op == "resume":
                        if not re.fullmatch(r"[0-9a-f]{12}_[a-z0-9_]+", revision):
                            continue
                        launch.write_text("STRATEGY_RESUME=" + revision + "\n")
                    subprocess.run([SYSTEMCTL, "start", unit(slot)], check=False)
                finally:
                    launch.unlink(missing_ok=True)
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
