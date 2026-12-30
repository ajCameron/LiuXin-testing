"""Read-only budget observer, isolated from test monkeypatches."""

from __future__ import annotations

import json
import os
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from liuxin_testing.ownership import check_budget


def main():
    config = json.loads(sys.stdin.buffer.readline())
    stopped = threading.Event()

    def parent_closed():
        # A daemon blocked in BufferedReader.read would hold its shutdown lock
        # when the main thread exits after a budget violation.
        os.read(sys.stdin.fileno(), 1)
        stopped.set()

    threading.Thread(target=parent_closed, daemon=True).start()
    while not stopped.wait(0.5):
        try:
            check_budget(
                Path(config["root"]), Path(config["scratch"]), config["bounds"]
            )
        except Exception as error:
            print(f"Budget observer: {error}", flush=True)
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
