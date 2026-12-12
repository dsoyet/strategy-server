"""One systemd transient service per run, or detached process on Windows."""

import os
import subprocess
import sys
from time import time

from common import DATA, ROOT
from store import db, finish, record

# isort: split
import psutil

SYSTEMD = sys.platform == "linux"
SCOPE = ["--user"] if SYSTEMD and os.getuid() != 0 else []
children = {}


def launch(rid, paper=False):
    command = [sys.executable, "-B", str(ROOT / "app/worker.py"), rid]
    env = {**os.environ, "STRATEGY_HOME": str(DATA)}
    env.pop("PAPER_CONTROL", None)
    if paper:
        from authorization import control
        from trading_server.strategy_sim import instance_key

        env["PAPER_RUN_KEY"] = instance_key(control(), rid).hex()
    if SYSTEMD:
        unit = "strategy-" + rid + ".service"
        with db(True) as c:
            c.execute("UPDATE runs SET unit=? WHERE id=?", (unit, rid))
        subprocess.run(
            [
                "systemd-run",
                *SCOPE,
                "--collect",
                "--quiet",
                "--unit=" + unit,
                "--property=Restart=no",
                "--property=TimeoutStopSec=45s",
                "--property=NoNewPrivileges=yes",
                "--working-directory=" + str(ROOT),
                "--setenv=STRATEGY_HOME=" + str(DATA),
                "--setenv=PYTHONPATH=" + os.environ.get("PYTHONPATH", ""),
                *(["--setenv=PAPER_RUN_KEY"] if paper else []),
                *command,
            ],
            check=True,
            env=env,
            timeout=10,
        )
    else:
        p = subprocess.Popen(
            command,
            cwd=ROOT,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP
            | subprocess.DETACHED_PROCESS,
        )
        children[rid] = p


def unit_status(unit):
    result = subprocess.run(
        ["systemctl", *SCOPE, "show", unit, "-p", "ActiveState", "-p", "MainPID"],
        capture_output=True,
        text=True,
        timeout=4,
        check=False,
    )
    data = dict(
        line.split("=", 1) for line in result.stdout.splitlines() if "=" in line
    )
    if "ActiveState" not in data:
        raise RuntimeError("systemd 状态不可用")
    return data


def reconcile():
    for rid, p in list(children.items()):
        if p.poll() is not None:
            children.pop(rid)
    with db() as c:
        active = c.execute("SELECT * FROM runs WHERE ended IS NULL").fetchall()
    for row in active:
        rid = row["id"]
        unit = unit_status(row["unit"]) if row["unit"] else None
        if not row["pid"]:
            if time() - row["started"] > 45 and (
                not unit or unit["ActiveState"] in ("inactive", "failed")
            ):
                finish(rid, "startup_failed")
            continue
        try:
            proc = psutil.Process(row["pid"])
            valid = (
                proc.create_time() == row["born"]
                and proc.status() != psutil.STATUS_ZOMBIE
                and proc.cmdline()[-1:] == [rid]
            )
        except psutil.NoSuchProcess:
            valid = False
        if (
            not valid
            and unit
            and unit["ActiveState"] == "active"
            and unit.get("MainPID") != str(row["pid"])
        ):
            raise RuntimeError("单元 PID 已变更，暂停启动")
        if not valid:
            finish(rid, "interrupted")
        elif unit and (
            unit.get("MainPID") != str(row["pid"]) or unit["ActiveState"] != "active"
        ):
            raise RuntimeError("策略进程与 systemd 不一致")
        elif row["stop"] and time() - row["stop"] > 45:
            with db(True) as c:
                record(c, rid, "协作停止超时，终止此策略进程", "log")
            if unit:
                subprocess.run(
                    ["systemctl", *SCOPE, "stop", "--no-block", row["unit"]],
                    check=True,
                    timeout=5,
                )
            else:
                proc.terminate()
