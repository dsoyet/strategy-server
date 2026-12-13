"""Project only this installation's order receipts onto native OMS data."""

import json
import os
from datetime import timedelta, timezone
from pathlib import Path

VIEWS = Path("/run/strategy-views")
CACHE = Path("/var/lib/strategy-discovery")
CHINA = timezone(timedelta(hours=8))
STATUS = {
    "SUBMITTING": "未确认",
    "NOTTRADED": "未成交",
    "PARTTRADED": "部分成交",
    "ALLTRADED": "全部成交",
    "CANCELLED": "已撤销",
    "REJECTED": "拒单",
}


def receipt(run, account, order_id, req, sent, rejected=False):
    side = "买" if req.direction.name == "LONG" else "卖"
    action = {
        "OPEN": "开",
        "CLOSE": "平",
        "CLOSETODAY": "平今",
        "CLOSEYESTERDAY": "平昨",
    }.get(req.offset.name, "入" if side == "买" else "出")
    return dict(
        run=run,
        account=account,
        id=order_id,
        symbol=req.vt_symbol,
        direction=req.direction.name,
        side=side + action,
        sent=sent,
        volume=str(req.volume),
        price="市价" if req.type.name == "MARKET" else str(req.price),
        status="拒单" if rejected else "未确认",
        observed=0,
        fills={},
    )


def reconcile(rows, gateway, account, orders, trades, observed):
    if not account:
        return
    index = {
        r["id"]: r
        for r in rows
        if r["account"] == account
        and r["id"].startswith(gateway + ".")
        and r["sent"] <= observed
    }
    if not index:
        return

    def matches(r, item):
        return (
            r
            and item.gateway_name == gateway
            and item.vt_symbol == r["symbol"]
            and getattr(item.direction, "name", None) == r["direction"]
            and (not item.datetime or item.datetime.timestamp() >= r["sent"] - 2)
        )

    for item in orders:
        r = index.get(item.vt_orderid)
        if not matches(r, item) or observed < r["observed"]:
            continue
        extra = item.extra or {}
        status = STATUS.get(item.status.name, "未确认")
        if getattr(item, "lifecycle_state", None) == "EXPIRED":
            status = "已过期"
        if extra.get("uncertain"):
            status = "未确认"
        if extra.get("exchange_order_id"):
            r["exchange"] = str(extra["exchange_order_id"])
        if r["status"] in ("已撤销", "全部成交", "拒单", "已过期") and status in (
            "未确认",
            "未成交",
            "部分成交",
        ):
            continue
        r.update(status=status, observed=observed)

    # Portfolio history may reference the exchange order ID instead of the client ID.
    exchanges = {
        (r["symbol"], r["exchange"]): r for r in index.values() if r.get("exchange")
    }
    for trade in trades:
        r = index.get(trade.vt_orderid)
        if not r and (trade.extra or {}).get("order_reference") == "exchange_order_id":
            r = exchanges.get(
                (trade.vt_symbol, str(trade.extra.get("exchange_order_id")))
            )
        if not matches(r, trade) or not trade.tradeid:
            continue
        at = (
            trade.datetime.astimezone(CHINA).strftime("%Y-%m-%d %H:%M:%S")
            if trade.datetime
            else "—"
        )
        r["fills"][trade.vt_tradeid] = [
            at,
            r["id"],
            str(trade.volume),
            str(trade.price),
        ]


def merge(rows, path):
    try:
        previous = json.loads(path.read_bytes())
    except (OSError, ValueError):
        return
    for r in rows:
        other = previous.get(r["run"] + ":" + r["id"])
        if other and other["run"] == r["run"] and other["sent"] == r["sent"]:
            r["fills"].update(other["fills"])
            if other["observed"] > r["observed"]:
                r.update(status=other["status"], observed=other["observed"])
            if other.get("exchange"):
                r["exchange"] = other["exchange"]


def project(data, slot, installation):
    rows = data.pop("receipts", [])
    if not rows:
        return
    merge(rows, CACHE / slot / (installation + ".json"))
    data["orders"] = [
        [r[k] for k in ("id", "symbol", "side", "volume", "price", "status")]
        for r in reversed(rows)
    ]
    fills = [fill for r in rows for fill in r["fills"].values()]
    if fills:
        data["fills"] = sorted(fills, reverse=True)


def collect():
    from production.admin import valid

    tracked = {}
    try:
        folders = list(VIEWS.iterdir())
    except OSError:
        return tracked
    for folder in folders:
        if not valid(folder.name) or folder.is_symlink():
            continue
        try:
            with os.fdopen(
                os.open(
                    folder / "view.json", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
                )
            ) as f:
                view = json.load(f)
            rows = view.get("receipts")
            if not rows:
                continue
            installation = view["installation"]
            if Path(installation).name != installation:
                continue
            path = CACHE / folder.name / (installation + ".json")
            merge(rows, path)
            tracked[path] = rows
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
    return tracked


def update(tracked, gateway, snap, observed):
    for path, rows in tracked.items():
        if not any(r["id"].startswith(gateway + ".") for r in rows):
            continue
        reconcile(
            rows,
            gateway,
            snap["status"].get("trading_account"),
            snap["orders"],
            snap["trades"],
            observed,
        )
        path.parent.mkdir(exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps({r["run"] + ":" + r["id"]: r for r in rows}))
        tmp.replace(path)
