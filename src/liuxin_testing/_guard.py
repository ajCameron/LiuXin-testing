"""Independent lifetime guard: survives launcher death, then stops its writers."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

# Absolute script execution also works when Python's isolated mode is in use.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from liuxin_testing.ownership import (
    alive,
    atomic_json,
    check_budget,
    identity,
    read_json,
    run_lease,
)
from liuxin_testing.process import (
    descendants,
    group_members,
    stop_group,
    stop_identities,
)


def main():
    path = Path(sys.argv[1])
    config = read_json(path)
    path.unlink()
    destination = Path(config["record"])
    run_id = Path(config["scratch"]).name
    lease = run_lease(Path(config["root"]) / "runs" / (run_id + ".guard.lock"))
    if not lease.__enter__():
        return 74
    record = dict(
        protocol=2,
        phase="launching",
        guard=identity(),
        host=identity()["host"],
        members=[],
        disposed=False,
    )
    cancelled = []
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda number, frame: cancelled.append(number))
    options = {"start_new_session": True} if os.name != "nt" else {}
    process = None
    job = None
    started = time.monotonic()
    try:
        state = read_json(Path(config["root"]) / "runs" / (run_id + ".json"))
        if state["state"] != "running" or not Path(config["scratch"]).is_dir():
            raise RuntimeError("Run was recovered before its guard started")
        if sys.platform.startswith("linux"):
            import ctypes

            api = ctypes.CDLL(None, use_errno=True)
            if api.prctl(36, 1, 0, 0, 0) != 0:  # PR_SET_CHILD_SUBREAPER
                raise OSError(
                    ctypes.get_errno(), "Cannot establish test lifetime subreaper"
                )
        with run_lease(destination.with_suffix(".launch.lock")) as acquired:
            if not acquired or read_json(destination).get("phase") != "prepared":
                return 74
            atomic_json(destination, record)
        worker_config = Path(config["scratch"]) / (destination.stem + "-launch.json")
        atomic_json(
            worker_config, dict(command=config["command"], record=str(destination))
        )
        os.environ["LIUXIN_TEST_SUPERVISED"] = "1"
        worker_python, worker_env = sys.executable, None
        if os.name == "nt":
            # Avoid the venv redirector's private child Job: assign the actual
            # waiting interpreter to our Job before it can create user workers.
            worker_python = getattr(sys, "_base_executable", sys.executable)
            worker_env = dict(os.environ, __PYVENV_LAUNCHER__=sys.executable)
        process = subprocess.Popen(
            [
                worker_python,
                str(Path(__file__).with_name("_worker.py")),
                str(worker_config),
            ],
            env=worker_env,
            **options,
        )
        deadline = time.monotonic() + 30
        while True:
            if (
                config["timeout"] is not None
                and time.monotonic() - started >= config["timeout"]
            ):
                raise subprocess.TimeoutExpired(config["command"], config["timeout"])
            record = read_json(destination)
            if record.get("phase") == "ready":
                break
            if cancelled or not alive(config["parent"]) or process.poll() is not None:
                raise RuntimeError("Worker launch was interrupted")
            if time.monotonic() >= deadline:
                raise RuntimeError("Worker registration deadline exceeded")
            time.sleep(0.01)
        if os.name == "nt":
            from liuxin_testing._winjob import Job

            job = Job(process)
        while time.monotonic() < deadline:
            with run_lease(destination.with_suffix(".launch.lock")) as acquired:
                if acquired:
                    if (
                        config["timeout"] is not None
                        and time.monotonic() - started >= config["timeout"]
                    ):
                        raise subprocess.TimeoutExpired(
                            config["command"], config["timeout"]
                        )
                    record["phase"] = "running"
                    atomic_json(destination, record)
                    break
            time.sleep(0.01)
        else:
            raise RuntimeError("Worker registration lease deadline exceeded")
        next_budget = 0
        while True:
            if os.name != "nt":
                record["members"] = descendants(os.getpid()) + group_members(
                    process.pid
                )
            else:
                import psutil

                try:
                    record["members"] = [
                        identity(p.pid)
                        for p in psutil.Process(process.pid).children(recursive=True)
                    ] + [identity(process.pid)]
                except psutil.NoSuchProcess:
                    pass
            atomic_json(destination, record)
            code = process.poll()
            if os.name != "nt":
                # Reap adopted orphans throughout a long-running command. Keep
                # Popen's own leader for poll()/wait(); other descendants may
                # still have a living parent and are not ours to reap yet.
                for owner in record["members"]:
                    if owner["pid"] == process.pid:
                        continue
                    try:
                        os.waitpid(owner["pid"], os.WNOHANG)
                    except ChildProcessError:
                        pass
            if code is not None:
                record.update(reason="exit", returncode=code)
                break
            if cancelled or not alive(config["parent"]):
                record["reason"] = "cancelled" if cancelled else "parent-exit"
                break
            if (
                config["timeout"] is not None
                and time.monotonic() - started > config["timeout"]
            ):
                record["reason"] = "timeout"
                break
            if time.monotonic() >= next_budget:
                check_budget(
                    Path(config["root"]), Path(config["scratch"]), config["bounds"]
                )
                next_budget = time.monotonic() + 1
            time.sleep(0.1)
    except subprocess.TimeoutExpired:
        record.update(reason="timeout")
    except BaseException as error:
        record.update(reason="guard-error", cleanup_error=str(error))
    finally:
        try:
            if process is not None:
                if job:
                    job.close()
                elif os.name != "nt":
                    stop_group(process.pid)
                elif process.poll() is None:
                    process.kill()
                process.wait(timeout=5)
                # Linux orphans (including setsid children) reparent to this guard.
                # Keep reaping until no owned child can continue writing.
                for _ in range(3):
                    remaining = descendants(os.getpid())
                    stop_identities(remaining)
                    if not any(alive(owner) for owner in descendants(os.getpid())):
                        break
                if any(alive(owner) for owner in descendants(os.getpid())):
                    raise RuntimeError("Owned descendants survived shutdown")
            if os.name != "nt":
                while True:
                    try:
                        if os.waitpid(-1, os.WNOHANG)[0] == 0:
                            break
                    except ChildProcessError:
                        break
            record["disposed"] = True
        except BaseException as error:
            record["cleanup_error"] = str(error)
        try:
            atomic_json(destination, record)
        finally:
            lease.__exit__(None, None, None)
    return (
        0 if record.get("reason") == "exit" and not record.get("cleanup_error") else 1
    )


if __name__ == "__main__":
    raise SystemExit(main())
