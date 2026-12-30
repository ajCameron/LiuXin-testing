"""Development runner and recovery commands."""

import argparse
import json
import signal
import subprocess
import sys

from .ownership import CleanupError, inventory, recover
from .process import run_process


def main(argv=None):
    parser = argparse.ArgumentParser(prog="liuxin-test")
    sub = parser.add_subparsers(dest="action", required=True)
    run = sub.add_parser("run")
    run.add_argument("--timeout", type=float)
    run.add_argument("command", nargs=argparse.REMAINDER)
    sub.add_parser("inventory")
    sub.add_parser("recover")
    clean = sub.add_parser("clean")
    clean.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.action == "inventory":
            print(json.dumps(inventory(), indent=2))
            return 0
        if args.action in ("recover", "clean"):
            result = recover(dry_run=getattr(args, "dry_run", False))
            print(json.dumps(result, indent=2))
            return int(any(row["status"] == "cleanup-pending" for row in result))
        command = args.command
        if command and command[0] == "--":
            command = command[1:]
        if not command:
            parser.error("run requires a command after --")
        signal.signal(
            signal.SIGTERM,
            lambda number, frame: (_ for _ in ()).throw(KeyboardInterrupt()),
        )
        result = run_process(command, timeout=args.timeout)
        return result.returncode if result.returncode >= 0 else 128 - result.returncode
    except subprocess.TimeoutExpired:
        print("Test deadline exceeded", file=sys.stderr)
        return 124
    except KeyboardInterrupt:
        return 130
    except CleanupError as error:
        print(f"Test cleanup/budget gate failed: {error}", file=sys.stderr)
        return 74


if __name__ == "__main__":
    raise SystemExit(main())
