"""Register before executing user code; an abandoned launch can only exit."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from liuxin_testing.ownership import alive, atomic_json, identity, read_json, run_lease


def main():
    config_path = Path(sys.argv[1])
    config = read_json(config_path)
    destination = Path(config["record"])
    deadline = time.monotonic() + 30
    registered = False
    while time.monotonic() < deadline:
        # Cancellation and registration share a lease. A delayed bootstrap can
        # never overwrite cancellation or recreate a removed scratch directory.
        if not destination.parent.exists():
            return 74
        with run_lease(destination.with_suffix(".launch.lock")) as acquired:
            if acquired:
                record = read_json(destination)
                if record.get("disposed") or not alive(record["guard"]):
                    return 74
                if not registered:
                    if record.get("phase") != "launching":
                        return 74
                    record.update(pgid=os.getpid(), members=[identity()], phase="ready")
                    atomic_json(destination, record)
                    registered = True
                elif record.get("phase") == "running":
                    break
        time.sleep(0.01)
    else:
        return 74
    config_path.unlink(missing_ok=True)
    command = config["command"]
    if os.name == "nt":
        os.environ.pop("__PYVENV_LAUNCHER__", None)
        # This bootstrap has already been assigned to the kill-on-close Job;
        # its command inherits membership. POSIX exec preserves the recorded PID.
        return subprocess.call(command)
    os.execvpe(command[0], command, os.environ)


if __name__ == "__main__":
    raise SystemExit(main())
