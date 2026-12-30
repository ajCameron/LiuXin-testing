"""Private run records, conservative recovery and verified deletion."""

from __future__ import annotations

import contextlib
import json
import os
import platform
import shutil
import socket
import stat
import sys
import tempfile
import time
import uuid
from pathlib import Path

import psutil

GIB = 1024**3
HOST = socket.gethostname() + ":" + platform.system()
NAMESPACE = (
    os.readlink("/proc/self/ns/pid") if Path("/proc/self/ns/pid").exists() else None
)


class CleanupError(RuntimeError):
    pass


def identity(pid=None):
    process = psutil.Process(pid or os.getpid())
    # Linux epoch creation times move when the system clock is corrected. The
    # kernel start tick and boot UUID remain stable and still prevent PID reuse.
    if Path("/proc/sys/kernel/random/boot_id").exists():
        try:
            stat_text = Path(f"/proc/{process.pid}/stat").read_text()
        except (FileNotFoundError, ProcessLookupError) as error:
            # Exit before open gives ENOENT; exit after open can give ESRCH on
            # read. Both mean this process disappeared, as in psutil's API.
            # Permission and other I/O failures must still fail closed.
            raise psutil.NoSuchProcess(process.pid) from error
        fields = stat_text.rsplit(")", 1)[1].split()
        created = int(fields[19])
        boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    else:
        created, boot = process.create_time(), None
    return {
        "pid": process.pid,
        "created": created,
        "boot": boot,
        "host": HOST,
        "namespace": NAMESPACE,
    }


def alive(owner):
    """Unknown identity is live for deletion purposes (fail closed)."""
    if owner.get("host") != HOST:
        return True
    boot_file = Path("/proc/sys/kernel/random/boot_id")
    if (
        boot_file.exists()
        and owner.get("boot")
        and owner["boot"] != boot_file.read_text().strip()
    ):
        return False  # Nothing from the previous kernel can still be a writer.
    if owner.get("namespace") != NAMESPACE:
        return True
    try:
        current = identity(owner["pid"])
        p = psutil.Process(owner["pid"])
        return (
            current["created"] == owner["created"]
            and current["boot"] == owner.get("boot")
            and p.status() != psutil.STATUS_ZOMBIE
        )
    except (psutil.NoSuchProcess, FileNotFoundError):
        return False
    except (psutil.AccessDenied, KeyError, PermissionError):
        return True


def atomic_json(path, value):
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".new")
    try:
        with temporary.open("x", encoding="utf-8") as output:
            json.dump(value, output, indent=2)
            output.write("\n")
            output.flush()
            os.fsync(output.fileno())
        # Windows readers may briefly deny replacement of the destination.
        for pause in (0, 0.01, 0.05, 0.1, 0.2, 0.5, 1):
            time.sleep(pause)
            try:
                os.replace(temporary, path)
                break
            except PermissionError:
                if pause == 1:
                    raise
    finally:
        temporary.unlink(missing_ok=True)


def read_json(path):
    """Retry Windows sharing conflicts without treating a record as absent."""
    for pause in (0, 0.01, 0.05, 0.1, 0.2, 0.5, 1):
        time.sleep(pause)
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except PermissionError:
            if pause == 1:
                raise


def root_path():
    value = os.environ.get("LIUXIN_TEST_ROOT")
    if value:
        return Path(value).absolute()
    base = (
        os.environ.get("LOCALAPPDATA")
        if os.name == "nt"
        else os.environ.get("XDG_STATE_HOME")
    )
    return Path(base or Path.home() / ".local/state") / "liuxin-testing"


def safe_root(root):
    root = Path(root).absolute()
    for item in (root, *root.parents):
        if item.is_symlink():
            raise CleanupError(f"Registry path contains a link: {item}")
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    if os.name != "nt" and root.stat().st_uid != os.getuid():
        raise CleanupError("Registry is not owned by this user")
    for name in ("runs", "scratch", "evidence"):
        path = root / name
        if path.is_symlink():
            raise CleanupError(f"Registry path contains a link: {path}")
        path.mkdir(exist_ok=True, mode=0o700)
    return root


@contextlib.contextmanager
def registry_lock(root):
    safe_root(root)
    path = root / "registry.lock"
    if path.is_symlink():
        raise CleanupError("Registry lock is a link")
    with path.open("a+b") as stream:
        if os.name == "nt":
            import msvcrt

            if stream.tell() == 0:
                stream.write(b"0")
                stream.flush()
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            if os.name == "nt":
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


@contextlib.contextmanager
def run_lease(path):
    """An OS-held lease also protects owners hidden by a PID namespace."""
    if path.is_symlink():
        raise CleanupError("Linked run lease")
    with path.open("a+b") as stream:
        acquired = False
        try:
            if os.name == "nt":
                import msvcrt

                if stream.tell() == 0:
                    stream.write(b"0")
                    stream.flush()
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            acquired = True
        except (OSError, BlockingIOError):
            pass
        try:
            yield acquired
        finally:
            if acquired:
                if os.name == "nt":
                    stream.seek(0)
                    msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def size(path):
    total = 0
    for directory, dirs, files in os.walk(path, followlinks=False):
        dirs[:] = [d for d in dirs if not (Path(directory) / d).is_symlink()]
        for name in files:
            try:
                info = (Path(directory) / name).lstat()
                if stat.S_ISREG(info.st_mode):
                    total += info.st_size
            except FileNotFoundError:
                pass
    return total


def remove_tree(path, boundary):
    """Never follow links or cross filesystem/mount boundaries; verify removal."""
    path, boundary = Path(path).absolute(), Path(boundary).resolve()
    if path == boundary or not path.is_relative_to(boundary):
        raise CleanupError(f"Unowned deletion: {path}")
    for ancestor in (path, *path.parents):
        if ancestor == boundary:
            break
        if ancestor.is_symlink():
            raise CleanupError(f"Linked cleanup path: {ancestor}")
    if not path.exists():
        return
    device = boundary.stat().st_dev
    for directory, dirs, _ in os.walk(path, followlinks=False):
        for name in [".", *dirs]:
            candidate = Path(directory) / name
            if not candidate.is_symlink() and (
                candidate.stat().st_dev != device or os.path.ismount(candidate)
            ):
                raise CleanupError(f"Mount boundary in scratch: {candidate}")
    error = None
    for pause in (0, 0.05, 0.2, 0.5, 1):
        time.sleep(pause)
        try:
            shutil.rmtree(path)
        except FileNotFoundError:
            return
        except OSError as exc:
            error = exc
        if not path.exists():
            return
    raise CleanupError(f"Could not remove {path}: {error}")


def records(root):
    for path in sorted((root / "runs").glob("*.json")):
        if path.is_symlink():
            continue
        try:
            record = read_json(path)
            token = record["id"]
            if (
                len(token) != 32
                or any(c not in "0123456789abcdef" for c in token)
                or path.stem != token
            ):
                continue
            if record.get("schema") != 1:
                continue
            yield path, record
        except (ValueError, KeyError, OSError):
            continue


def inventory(root=None):
    root = safe_root(root or root_path())
    return [
        dict(
            r,
            scratch_bytes=size(root / "scratch" / r["id"]),
            owner_live=alive(r["owner"]),
        )
        for _, r in records(root)
    ]


def limits():
    return {
        name: int(os.environ.get("LIUXIN_TEST_" + name.upper(), default))
        for name, default in [
            ("run_bytes", 10 * GIB),
            ("total_bytes", 20 * GIB),
            ("free_bytes", 10 * GIB),
        ]
    }


def check_budget(root, scratch=None, bounds=None):
    bounds = limits() if bounds is None else bounds
    if scratch and size(scratch) > bounds["run_bytes"]:
        raise CleanupError("Run scratch budget exceeded")
    if size(root / "scratch") > bounds["total_bytes"]:
        raise CleanupError("Total scratch budget exceeded")
    volumes = [root]
    backing = os.environ.get("LIUXIN_TEST_BACKING_VOLUME")
    if "microsoft" in platform.release().lower():
        backing = backing or "/mnt/c"
        if not Path(backing).is_dir():
            raise CleanupError(
                "Set LIUXIN_TEST_BACKING_VOLUME to the WSL backing volume"
            )
    if backing:
        volumes.append(Path(backing))
    for volume in volumes:
        if shutil.disk_usage(volume).free < bounds["free_bytes"]:
            raise CleanupError(f"Free-space floor reached on {volume}")


def _recover(root, dry_run=False):
    results = []
    for path, record in records(root):
        if record["state"] == "complete":
            continue
        closed_local = record["state"] in ("retained", "cleanup-pending") and (
            record["owner"].get("host") == HOST
            and record["owner"].get("namespace") == NAMESPACE
        )
        leased_local = record.get("lease_required") and (
            record["owner"].get("host") == HOST
            and record["owner"].get("namespace") == NAMESPACE
        )
        if not closed_local and not leased_local and alive(record["owner"]):
            continue
        if record.get("retain_until", 0) > time.time():
            continue
        with run_lease(root / "runs" / (record["id"] + ".lock")) as acquired:
            if not acquired:
                continue
            # Another recovery/close may have finished since the snapshot.
            if not path.exists():
                continue
            record = read_json(path)
            if (
                record["state"] == "complete"
                or record.get("retain_until", 0) > time.time()
            ):
                continue
            with run_lease(
                root / "runs" / (record["id"] + ".guard.lock")
            ) as guard_acquired:
                if not guard_acquired:
                    continue
                scratch = root / "scratch" / record["id"]
                evidence = root / "evidence" / record["id"]
                workers = set(evidence.glob("worker-*.json"))
                workers.update(evidence / name for name in record.get("workers", []))
                try:
                    for worker in workers:
                        if worker.is_symlink():
                            raise CleanupError("Linked worker record")
                    if not dry_run:
                        _clean_payload(root, record["id"], scratch, workers)
                        record.update(state="complete", recovered=time.time())
                        atomic_json(path, record)
                    results.append(
                        {
                            "id": record["id"],
                            "status": "eligible" if dry_run else "recovered",
                        }
                    )
                except (OSError, ValueError, CleanupError) as exc:
                    if not dry_run:
                        record.update(state="cleanup-pending", cleanup_error=str(exc))
                        atomic_json(path, record)
                    results.append(
                        {
                            "id": record["id"],
                            "status": "cleanup-pending",
                            "error": str(exc),
                        }
                    )
    return results


def recover(root=None, dry_run=False):
    root = safe_root(root or root_path())
    # Per-run owner/guard leases serialize recovery. External services must never
    # hold the registry-wide admission lock.
    return _recover(root, dry_run)


def _clean_payload(root, token, scratch, workers, *, retain=False):
    from .process import WorkerEvidenceError, dispose_worker
    from .resources import recover_resources

    deferred = []
    for path in workers:
        try:
            dispose_worker(path)
        except WorkerEvidenceError:
            # Physical disposal has already succeeded. Free the owned payload
            # before retrying the evidence write on a potentially full volume.
            deferred.append(path)
    recover_resources(root, token)
    if not retain:
        remove_tree(scratch, root / "scratch")
    for path in deferred:
        dispose_worker(path)


def prune_evidence(root):
    """Only completed managed evidence, by age and per-repository byte budget."""
    groups = {}
    for path, record in records(root):
        groups.setdefault(record["repo"], []).append((path, record))
    for rows in groups.values():
        rows.sort(key=lambda row: row[1]["started"])
        total = sum(size(root / "evidence" / r["id"]) for _, r in rows)
        for path, record in rows:
            if record["state"] != "complete" or record.get("preserve_evidence"):
                continue
            if time.time() - record["started"] < 14 * 86400 and total <= GIB:
                continue
            evidence = root / "evidence" / record["id"]
            count = size(evidence)
            remove_tree(evidence, root / "evidence")
            path.unlink()
            (root / "runs" / (record["id"] + ".lock")).unlink(missing_ok=True)
            (root / "runs" / (record["id"] + ".guard.lock")).unlink(missing_ok=True)
            total -= count


def _active_run(root, record):
    """Closed resources are retryable; an undisposed writer is still active."""
    if record["state"] in ("complete", "retained"):
        return False
    if record["state"] != "cleanup-pending" and alive(record["owner"]):
        return True
    evidence = root / "evidence" / record["id"]
    for name in record.get("workers", []):
        if Path(name).name != name or not (evidence / name).is_file():
            return True  # Missing ownership evidence is not an idle run.
    for path in evidence.glob("worker-*.json"):
        try:
            worker = read_json(path)
            if not worker.get("disposed") and (
                alive(worker["guard"])
                or any(alive(owner) for owner in worker.get("members", []))
            ):
                return True
        except (OSError, ValueError, KeyError):
            return True
    return False


class Run:
    def __init__(self, root=None, *, repo=None, retain=False, activate=True):
        self.activate = activate
        self.previous_bytecode = sys.dont_write_bytecode
        self.root = safe_root(root or root_path())
        self.id = uuid.uuid4().hex
        self.scratch = self.root / "scratch" / self.id
        self.evidence = self.root / "evidence" / self.id
        self.path = self.root / "runs" / (self.id + ".json")
        self.record = dict(
            schema=1,
            id=self.id,
            owner=identity(),
            lease_required=True,
            state="running",
            started=time.time(),
            repo=str(Path(repo or Path.cwd()).resolve()),
            parent=os.environ.get("LIUXIN_TEST_RUN_ID"),
            retain_until=0,
        )
        self.bounds = limits()
        self.record["limits"] = self.bounds
        self.retain = retain
        self.previous = {}
        self.previous_temp = tempfile.tempdir
        self.closed = False
        self.lease = None
        self._activated = False

    def __enter__(self):
        owns_lease = False
        try:
            _recover(self.root)
            with registry_lock(self.root):
                prune_evidence(self.root)
                check_budget(self.root, bounds=self.bounds)
                if (
                    not self.record["parent"]
                    and os.environ.get("LIUXIN_TEST_ALLOW_PARALLEL") != "1"
                ):
                    if any(_active_run(self.root, r) for _, r in records(self.root)):
                        raise CleanupError(
                            "Another test run is active; use LIUXIN_TEST_ALLOW_PARALLEL=1 explicitly"
                        )
                self.lease = run_lease(self.root / "runs" / (self.id + ".lock"))
                if not self.lease.__enter__():
                    self.lease.__exit__(None, None, None)
                    self.lease = None
                    raise CleanupError("Run lease collision")
                owns_lease = True
                atomic_json(self.path, self.record)
                self.scratch.mkdir(mode=0o700)
                self.evidence.mkdir(mode=0o700)
            if self.activate:
                env = self.environment()
                self.previous = {key: os.environ.get(key) for key in env}
                self.previous_temp = tempfile.tempdir
                self.previous_bytecode = sys.dont_write_bytecode
                self._activated = True
                os.environ.update(env)
                tempfile.tempdir = str(self.scratch / "tmp")
                sys.dont_write_bytecode = True
            return self
        except BaseException as error:
            # Python does not call __exit__ when __enter__ fails. No test has
            # started, so partial admission scratch must not be retained.
            if owns_lease:
                self.retain = False
                try:
                    self.close()
                except BaseException as cleanup_error:
                    error.add_note(f"Admission cleanup also failed: {cleanup_error}")
            raise

    def environment(self, base=None):
        env = dict(base or {})
        env.update(
            LIUXIN_TEST_ROOT=str(self.root),
            LIUXIN_TEST_RUN_ID=self.id,
            LIUXIN_TEST_SCRATCH=str(self.scratch),
            PYTHONDONTWRITEBYTECODE="1",
        )
        for key in (
            "TMPDIR",
            "TMP",
            "TEMP",
            "LIUXIN_SCRATCH_DIR",
            "LIUXIN_PREFS_DIR",
            "LIUXIN_CONFIG_DIR",
            "LIUXIN_CACHE_DIR",
            "XDG_CACHE_HOME",
            "HYPOTHESIS_STORAGE_DIRECTORY",
        ):
            path = self.scratch / (
                "tmp" if key in ("TMPDIR", "TMP", "TEMP") else key.lower()
            )
            path.mkdir(parents=True, exist_ok=True)
            env[key] = str(path)
        return env

    def close(self):
        if self.closed:
            return
        if self.lease is None:
            lease = run_lease(self.root / "runs" / (self.id + ".lock"))
            if not lease.__enter__():
                lease.__exit__(None, None, None)
                raise CleanupError("Another owner is already cleaning this run")
            self.lease = lease
        errors = []
        try:
            if self._activated:
                try:
                    tempfile.tempdir = self.previous_temp
                    for key, value in self.previous.items():
                        if value is None:
                            os.environ.pop(key, None)
                        else:
                            os.environ[key] = value
                    sys.dont_write_bytecode = self.previous_bytecode
                    self._activated = False
                except BaseException as error:
                    errors.append(error)
            self.record["state"] = "cleaning"
            try:
                atomic_json(self.path, self.record)
            except OSError as error:
                # In particular, ENOSPC must not stop us freeing owned payload.
                # The final record is mandatory; this progress update is not.
                self.record["progress_write_error"] = str(error)
            except BaseException as error:
                errors.append(error)
            try:
                workers = set(self.evidence.glob("worker-*.json"))
                workers.update(
                    self.evidence / name for name in self.record.get("workers", [])
                )
                _clean_payload(
                    self.root, self.id, self.scratch, workers, retain=self.retain
                )
                if self.retain:
                    self.record.update(
                        state="retained", retain_until=time.time() + 86400
                    )
                else:
                    self.record["state"] = "complete"
            except BaseException as error:
                errors.append(error)
            if errors:
                self.record.update(
                    state="cleanup-pending", cleanup_error=str(errors[0])
                )
            else:
                self.record.pop("cleanup_error", None)
            self.record["finished"] = time.time()
            try:
                atomic_json(self.path, self.record)
            except BaseException as error:
                errors.append(error)
            if errors:
                for extra in errors[1:]:
                    errors[0].add_note(f"Additional cleanup failure: {extra}")
                raise errors[0]
            # A failed close remains retryable after I/O or resource recovery.
            self.closed = True
        finally:
            if self.lease is not None:
                lease, self.lease = self.lease, None
                lease.__exit__(None, None, None)

    def __exit__(self, kind, error, traceback):
        try:
            self.close()
        except (CleanupError, OSError):
            if error is None and not self.record.get("returncode"):
                raise
            # Keep the original failure, and its durable cleanup-pending record.
            import warnings

            warnings.warn(f"Cleanup pending: {self.path}", RuntimeWarning, stacklevel=2)
