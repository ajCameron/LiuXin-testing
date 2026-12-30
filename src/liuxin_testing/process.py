"""Bounded process lifetimes, including descendants after the leader exits."""

from __future__ import annotations

import contextlib
import os
import signal
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

import psutil

from .ownership import (
    CleanupError,
    Run,
    alive,
    atomic_json,
    identity,
    read_json,
    root_path,
    run_lease,
)


class WorkerEvidenceError(OSError):
    """The worker stopped, but its final evidence could not be persisted."""


# Only failed writes after verified physical disposal are remembered. This also
# lets an interactive owner retry evidence while its own PID is still alive.
_pending_disposals = {}


def _write_disposed(path, record):
    finished = dict(record, disposed=True)
    try:
        atomic_json(path, finished)
    except OSError as error:
        _pending_disposals[path] = record
        raise WorkerEvidenceError(str(error)) from error
    _pending_disposals.pop(path, None)


def group_members(pgid):
    found = []
    if os.name == "nt":
        return found
    for p in psutil.process_iter(["pid", "create_time", "status"]):
        try:
            if p.info["status"] != psutil.STATUS_ZOMBIE and os.getpgid(p.pid) == pgid:
                found.append(identity(p.pid))
        except (
            psutil.NoSuchProcess,
            psutil.AccessDenied,
            ProcessLookupError,
            FileNotFoundError,
        ):
            pass
    return found


def stop_group(pgid, grace=5):
    # Called only by a live owner of the group, or after an identity anchor check.
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(pgid, sig)
        except ProcessLookupError:
            return
        end = time.monotonic() + grace
        while time.monotonic() < end:
            if not group_members(pgid):
                return
            time.sleep(0.05)
    if group_members(pgid):
        raise CleanupError(f"Owned process group {pgid} did not stop")


def descendants(pid):
    """Snapshot descendants by parent links, without wall-clock comparisons."""
    rows = list(psutil.process_iter(["pid", "ppid"]))
    owned = {pid}
    while True:
        expanded = owned | {p.pid for p in rows if p.info["ppid"] in owned}
        if expanded == owned:
            break
        owned = expanded
    result = []
    for child in owned - {pid}:
        try:
            result.append(identity(child))
        except (psutil.NoSuchProcess, FileNotFoundError):
            pass
    return result


def stop_identities(members, grace=5):
    for force in (False, True):
        remaining = [owner for owner in members if alive(owner)]
        for owner in remaining:
            current = identity()
            if (
                owner.get("host") != current["host"]
                or owner.get("namespace") != current["namespace"]
            ):
                raise CleanupError("Cannot signal a foreign process identity")
            try:
                process = psutil.Process(owner["pid"])
                process.kill() if force else process.terminate()
            except psutil.NoSuchProcess:
                pass
        end = time.monotonic() + grace
        while any(alive(owner) for owner in remaining) and time.monotonic() < end:
            time.sleep(0.05)
    if any(alive(owner) for owner in members):
        raise CleanupError("Registered worker did not stop")


def dispose_record(record):
    if record.get("disposed"):
        return
    current = identity()
    guard = record.get("guard", {})
    if (
        guard.get("host") == current["host"]
        and current.get("boot")
        and guard.get("boot")
        and guard["boot"] != current["boot"]
    ):
        return  # Old process-group numbers may now belong to unrelated processes.
    members = record.get("members", [])
    local = identity()
    if any(
        owner.get("host") != local["host"]
        or owner.get("namespace") != local["namespace"]
        for owner in members
    ):
        raise CleanupError("Worker belongs to another process namespace")
    if os.name != "nt":
        pgid = record["pgid"]
        anchors = [owner for owner in members if alive(owner)]
        if any(os.getpgid(owner["pid"]) == pgid for owner in anchors):
            stop_group(pgid)
        elif group_members(pgid):
            raise CleanupError("Process group has no verified identity anchor")
    stop_identities(members)


def dispose_worker(path):
    """Cancel launch under the same lease used by the registering bootstrap."""
    if path.is_symlink() or not path.is_file():
        raise CleanupError(f"Missing or linked worker evidence: {path}")
    with run_lease(path.with_suffix(".launch.lock")) as acquired:
        if not acquired:
            raise CleanupError("Worker registration is still active; retry cleanup")
        record = read_json(path)
        if record.get("disposed"):
            _pending_disposals.pop(path, None)
            return
        if _pending_disposals.get(path) == record:
            _write_disposed(path, record)
            return
        phase = record.get("phase")
        if phase != "prepared" and alive(record["guard"]):
            raise CleanupError("A lifetime guard is still running")
        if record.get("protocol") == 2 and phase in ("prepared", "launching"):
            # No user command can run before a bootstrap changes this record to
            # ready and the guard grants running. A late bootstrap observes this
            # cancellation under this lease and exits without executing it.
            record.update(disposed=True, phase="cancelled")
            # Cancellation must persist before scratch can be freed: a late
            # bootstrap might otherwise still launch the user command.
            atomic_json(path, record)
        else:
            dispose_record(record)
            _write_disposed(path, record)


def stop_process(process, *, grace=5):
    """For processes created by owned_process, always close pipes and reap."""
    if getattr(process, "_liuxin_stopped", False):
        record_path = getattr(process, "_liuxin_record", None)
        if record_path in _pending_disposals:
            dispose_worker(record_path)
        return
    try:
        job = getattr(process, "_liuxin_job", None)
        if job is not None:
            job.close()
        elif os.name != "nt":
            stop_group(process.pid, grace)
        elif process.poll() is None:
            process.kill()
        if process.poll() is None:
            process.wait(timeout=grace)
        process._liuxin_stopped = True
        record_path = getattr(process, "_liuxin_record", None)
        if record_path:
            record = read_json(record_path)
            _write_disposed(record_path, record)
    finally:
        for stream in (process.stdin, process.stdout, process.stderr):
            if stream is not None:
                stream.close()


def start_process(args, *, register=True, **options):
    """Start an explicitly owned interactive process; always pair with stop_process."""
    if os.name == "nt":
        options["creationflags"] = options.get("creationflags", 0) | 0x4
    else:
        options["start_new_session"] = True
    process = subprocess.Popen(args, **options)
    try:
        if os.name == "nt":
            from ._winjob import Job

            process._liuxin_job = Job(process)
            Job.resume(process)
        run_id = os.environ.get("LIUXIN_TEST_RUN_ID")
        if run_id and register:
            path = (
                root_path()
                / "evidence"
                / run_id
                / ("worker-" + uuid.uuid4().hex + ".json")
            )
            process._liuxin_record = path
            atomic_json(
                path,
                dict(
                    guard=identity(),
                    host=identity()["host"],
                    pgid=process.pid,
                    members=[identity(process.pid)],
                    disposed=False,
                ),
            )
        return process
    except BaseException:
        stop_process(process)
        raise


@contextlib.contextmanager
def owned_process(args, **options):
    """Interactive fixture child. Use run_process for parent-death supervision."""
    process = start_process(args, **options)
    try:
        yield process
    finally:
        stop_process(process)


def run_process(
    command, *, timeout=None, check=False, capture_output=False, input=None, **options
):
    """subprocess.run subset, with parent-owned scratch and an independent guard.

    Output capture is bounded at 8 MiB per stream. Use a file for larger reports.
    Command arguments/environment are transient, never written to retained evidence.
    """
    if "start_new_session" in options:
        options.pop("start_new_session")
    if capture_output:
        if "stdout" in options or "stderr" in options:
            raise ValueError("capture_output conflicts with stdout/stderr")
        options.update(stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    # A run remains discoverable if this caller is killed. Child allocation cannot
    # escape merely because the child never executes its TemporaryDirectory exit.
    with Run(repo=options.get("cwd"), activate=False) as run:
        key = uuid.uuid4().hex
        config = run.scratch / ("command-" + key + ".json")
        record = run.evidence / ("worker-" + key + ".json")
        run.record.setdefault("workers", []).append(record.name)
        atomic_json(run.path, run.record)
        atomic_json(
            record,
            dict(
                protocol=2,
                phase="prepared",
                guard=identity(),
                members=[],
                disposed=False,
            ),
        )
        base_env = options.pop("env", None)
        env = run.environment(os.environ if base_env is None else base_env)
        payload = dict(
            command=list(map(str, command)),
            parent=identity(),
            timeout=timeout,
            record=str(record),
            root=str(run.root),
            scratch=str(run.scratch),
            bounds=run.bounds,
        )
        atomic_json(config, payload)
        # Use an absolute module script: isolated -I interpreters need no PYTHONPATH.
        guard = [
            sys.executable,
            str(Path(__file__).with_name("_guard.py")),
            str(config),
        ]
        stdin = options.pop("stdin", None)
        output_specs = {name: options.pop(name, None) for name in ("stdout", "stderr")}
        text_mode = options.pop("text", options.pop("universal_newlines", False))
        encoding = options.pop("encoding", None)
        errors = options.pop("errors", None)
        text_mode = text_mode or bool(encoding) or bool(errors)
        if input is not None:
            if stdin is not None:
                raise ValueError("stdin and input cannot be combined")
            stdin = tempfile.TemporaryFile(dir=run.scratch)
            stdin.write(
                input.encode(encoding or "utf-8", errors or "strict")
                if isinstance(input, str)
                else input
            )
            stdin.seek(0)
        captures = {}
        try:
            for name, spec in output_specs.items():
                if spec == subprocess.PIPE:
                    captures[name] = tempfile.TemporaryFile(dir=run.scratch)
                    output_specs[name] = captures[name]
            process = subprocess.Popen(
                guard, env=env, stdin=stdin, **output_specs, **options
            )
            try:
                while process.poll() is None:
                    for stream in captures.values():
                        if os.fstat(stream.fileno()).st_size > 8 * 1024**2:
                            raise CleanupError("Captured test output exceeded 8 MiB")
                    time.sleep(0.05)
            except BaseException:
                process.terminate()
                try:
                    process.wait(timeout=12)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
                raise
            finally:
                dispose_worker(record)
            data = read_json(record)
            values = {}
            for name, stream in captures.items():
                stream.seek(0)
                value = stream.read(8 * 1024**2 + 1)
                if len(value) > 8 * 1024**2:
                    raise CleanupError("Captured test output exceeded 8 MiB")
                values[name] = (
                    value.decode(encoding or "utf-8", errors or "strict")
                    if text_mode
                    else value
                )
            if data.get("reason") == "timeout":

                def as_bytes(value):
                    return (
                        value.encode(encoding or "utf-8", errors or "strict")
                        if isinstance(value, str)
                        else value
                    )

                raise subprocess.TimeoutExpired(
                    command,
                    timeout,
                    as_bytes(values.get("stdout")),
                    as_bytes(values.get("stderr")),
                )
            if data.get("reason") != "exit" or data.get("cleanup_error"):
                raise CleanupError(
                    f"Worker stopped: {data.get('reason')}; {data.get('cleanup_error', '')}"
                )
            result = subprocess.CompletedProcess(
                command,
                data.get("returncode", process.returncode),
                values.get("stdout"),
                values.get("stderr"),
            )
            run.record["returncode"] = result.returncode
            if check:
                result.check_returncode()
            return result
        finally:
            for stream in captures.values():
                stream.close()
            if input is not None and stdin is not None:
                stdin.close()
