"""Start the local paper exercise. No live configuration or real credentials."""

import os
import secrets
import socket
import subprocess
import sys
import time
import webbrowser
from urllib.request import urlopen

from common import ROOT


def main():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 8767))
    os.environ["STRATEGY_HOME"] = str(ROOT / "runtime" / "paper")
    os.environ["PAPER_CONTROL"] = secrets.token_hex(32)
    from authorization import browser_key

    session = browser_key()
    child_env = os.environ.copy()
    os.environ.pop("PAPER_CONTROL")

    def start(name):
        return subprocess.Popen(
            [sys.executable, "-B", ROOT / f"app/{name}.py"],
            env=child_env,
            stdout=subprocess.DEVNULL,
        )

    jobs = []
    try:
        for name in ("feed", "manager"):
            jobs.append(start(name))
        for _ in range(60):
            if any(p.poll() is not None for p in jobs):
                raise RuntimeError("模拟服务启动失败")
            try:
                with urlopen("http://127.0.0.1:8767/api/state", timeout=1):
                    break
            except OSError:
                time.sleep(0.25)
        else:
            raise TimeoutError("模拟服务未就绪")
        webbrowser.open("http://127.0.0.1:8767/#session=" + session)
        print("模拟环境已启动。请先停止策略，再按 Ctrl+C 结束。")
        while True:
            time.sleep(1)
            for index, name in enumerate(("feed", "manager")):
                if jobs[index].poll() is not None:
                    print("重新启动模拟服务", name)
                    jobs[index] = start(name)
                    time.sleep(2)
    except KeyboardInterrupt:
        pass
    finally:
        for job in jobs:
            if job.poll() is None:
                job.terminate()
            job.wait(timeout=10)


if __name__ == "__main__":
    main()
