"""Laptop CLI. Send only two reviewed files over the selected SSH connection."""

import argparse
import ast
import json
import subprocess
from pathlib import Path

from production.admin import LIMIT, valid, validate


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["install", "update", "remove"])
    parser.add_argument("region", choices=["aliyun", "ovh"])
    parser.add_argument("instance")
    parser.add_argument("directory", nargs="?", type=Path)
    args = parser.parse_args()
    if not valid(args.instance):
        parser.error(
            "use 1–20 lowercase letters, digits or underscores, starting with a letter"
        )
    data = b""
    if args.action != "remove":
        if not args.directory:
            parser.error("strategy directory required")
        source = (args.directory / "program.py").read_text(encoding="utf-8-sig")
        info = json.loads(
            (args.directory / "manifest.json").read_text(encoding="utf-8-sig")
        )
        version = validate(info, source, info["gateway"])
        if not any(
            isinstance(f, ast.FunctionDef) and f.name == "run"
            for f in ast.parse(source).body
        ):
            parser.error("expected def run(engine)")
        compile(source, "program.py", "exec")
        data = json.dumps([info, source], ensure_ascii=False).encode()
        if len(data) > LIMIT:
            parser.error("package too large")
    elif args.directory:
        parser.error("remove takes only region and instance")
    result = subprocess.run(
        [
            "ssh",
            "-T",
            "-o",
            "BatchMode=yes",
            args.region,
            "sudo",
            "-n",
            "/etc/strategy-admin",
            args.action,
            args.instance,
        ],
        input=data,
        stdout=subprocess.PIPE,
    )
    if result.returncode:
        raise SystemExit(result.returncode)
    expected = "removed" if args.action == "remove" else version
    if result.stdout.decode().strip() != f"{args.instance} {expected}":
        raise SystemExit("unexpected receipt, check the registry")
    print(args.region, args.instance, expected)


if __name__ == "__main__":
    main()
