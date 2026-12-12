"""Local sandbox paths. Never load a broker configuration from the Web."""

import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = Path(os.getenv("STRATEGY_HOME", ROOT / "runtime")).resolve()
DATA.mkdir(parents=True, exist_ok=True)
sys.path[:0] = [
    str(ROOT / ".venv/api"),
    str(ROOT / ".venv/script"),
    str(ROOT.parent / "trading-server/src"),
]
VERSION = "3B.1" if os.getenv("PAPER_CONTROL") or os.getenv("PAPER_RUN_KEY") else "3A.1"
GATE = "SIM_A"
SYMBOL = "SIM_A_SYMBOL.LOCAL"


def stamp(t):
    return datetime.fromtimestamp(t).strftime("%m/%d %H:%M:%S")


def endpoints():
    info = json.loads((DATA / "mock.json").read_text())
    addresses = [info[k] for k in ("rep", "pub")]
    for addr in addresses:
        if not re.fullmatch(r"tcp://127\.0\.0\.1:[0-9]{1,5}", addr):
            raise ValueError("only local mock RPC")
    return dict(zip(("主动请求地址", "推送订阅地址"), addresses))
