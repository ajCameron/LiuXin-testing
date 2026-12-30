"""Clean owned payload even when lifecycle bookkeeping hits an I/O failure."""

import errno
import sys
from pathlib import Path

import pytest

from liuxin_testing import Run, ownership, recover
from liuxin_testing import process as processes


@pytest.fixture
def registry(tmp_path, monkeypatch):
    root = tmp_path / "registry"
    monkeypatch.setenv("LIUXIN_TEST_ROOT", str(root))
    monkeypatch.delenv("LIUXIN_TEST_RUN_ID", raising=False)
    monkeypatch.setenv("LIUXIN_TEST_FREE_BYTES", "0")
    return root


def release_test_run(run):
    # Keep failing regression probes from leaking their own leases/scratch.
    if run.lease is not None:
        run.lease.__exit__(None, None, None)
        run.lease = None
    run.closed = False
    run.close()


@pytest.mark.parametrize("stage", ["record", "scratch", "evidence", "environment"])
@pytest.mark.parametrize("retain", [False, True])
def test_failed_admission_releases_lease_and_partial_scratch(
    registry, monkeypatch, stage, retain
):
    run = Run(retain=retain)
    original_json = ownership.atomic_json
    original_mkdir = Path.mkdir
    target = {
        "scratch": run.scratch,
        "evidence": run.evidence,
        "environment": run.scratch / "tmp",
    }.get(stage)

    def write(path, value):
        if path == run.path and stage == "record":
            raise OSError(errno.ENOSPC, "injected ownership record full")
        return original_json(path, value)

    def mkdir(path, *args, **kwargs):
        if path == target:
            raise OSError(errno.ENOSPC, "injected admission allocation full")
        return original_mkdir(path, *args, **kwargs)

    try:
        with monkeypatch.context() as patch:
            patch.setattr(ownership, "atomic_json", write)
            patch.setattr(Path, "mkdir", mkdir)
            with pytest.raises(OSError, match="injected"):
                run.__enter__()
        assert not run.scratch.exists()
        with ownership.run_lease(registry / "runs" / (run.id + ".lock")) as acquired:
            assert acquired, "failed __enter__ retained its run lease"
        with Run():
            pass
    finally:
        release_test_run(run)


@pytest.mark.parametrize("retry", ["close", "recover"])
def test_full_record_volume_does_not_prevent_payload_deletion(
    registry, monkeypatch, retry
):
    run = Run()
    run.__enter__()
    (run.scratch / "payload").write_bytes(b"x" * 4096)
    original_json = ownership.atomic_json

    def write(path, value):
        if path == run.path:
            raise OSError(errno.ENOSPC, "injected bookkeeping full")
        return original_json(path, value)

    try:
        with monkeypatch.context() as patch:
            patch.setattr(ownership, "atomic_json", write)
            with pytest.raises(OSError, match="injected bookkeeping full"):
                run.close()
        assert not run.scratch.exists()
        with ownership.run_lease(registry / "runs" / (run.id + ".lock")) as acquired:
            assert acquired, "failed bookkeeping retained its run lease"
        # Repairing I/O must permit retrying the same close operation.
        if retry == "close":
            run.close()
        else:
            assert recover()[0]["status"] == "recovered"
        assert ownership.read_json(run.path)["state"] == "complete"
    finally:
        release_test_run(run)


def test_stopped_worker_evidence_can_be_written_after_freeing_payload(
    registry, monkeypatch
):
    run = Run()
    run.__enter__()
    (run.scratch / "payload").write_bytes(b"x" * 4096)
    child = processes.start_process(
        [sys.executable, "-c", "import time; time.sleep(30)"]
    )
    original_json = processes.atomic_json

    def write(path, value):
        if path == child._liuxin_record and run.scratch.exists():
            raise OSError(errno.ENOSPC, "injected worker evidence full")
        return original_json(path, value)

    try:
        with monkeypatch.context() as patch:
            patch.setattr(processes, "atomic_json", write)
            with pytest.raises(OSError, match="injected worker evidence full"):
                processes.stop_process(child)
            assert child.poll() is not None
            run.close()
        assert not run.scratch.exists()
        assert ownership.read_json(child._liuxin_record)["disposed"]
        assert ownership.read_json(run.path)["state"] == "complete"
    finally:
        processes.stop_process(child)
        record = ownership.read_json(child._liuxin_record)
        record["disposed"] = True
        original_json(child._liuxin_record, record)
        release_test_run(run)


@pytest.mark.parametrize("persistent", [False, True])
@pytest.mark.parametrize("operation", ["close", "recover"])
def test_disposed_worker_write_failure_frees_payload_and_is_retryable(
    registry, monkeypatch, persistent, operation
):
    run = Run(activate=False)
    run.__enter__()
    worker = run.evidence / "worker-probe.json"
    child = processes.start_process(
        [sys.executable, "-c", "import time; time.sleep(30)"], register=False
    )
    owner = ownership.identity(child.pid)
    processes.stop_process(child)
    record = dict(guard=owner, members=[owner], pgid=child.pid, disposed=False)
    ownership.atomic_json(worker, record)
    (run.scratch / "payload").write_bytes(b"x" * 4096)
    if operation == "recover":
        run.lease.__exit__(None, None, None)
        run.lease = None
    original_json = processes.atomic_json

    def write(path, value):
        if path == worker and (persistent or run.scratch.exists()):
            raise OSError(errno.ENOSPC, "injected final worker write full")
        return original_json(path, value)

    try:
        with monkeypatch.context() as patch:
            patch.setattr(processes, "atomic_json", write)
            if operation == "recover":
                result = recover()
                assert result[0]["status"] == (
                    "cleanup-pending" if persistent else "recovered"
                )
            elif persistent:
                with pytest.raises(OSError, match="injected final worker write full"):
                    run.close()
            else:
                run.close()
        assert not run.scratch.exists()
        if persistent:
            assert ownership.read_json(run.path)["state"] == "cleanup-pending"
            assert recover()[0]["status"] == "recovered"
        assert ownership.read_json(worker)["disposed"]
        assert worker not in processes._pending_disposals
        assert ownership.read_json(run.path)["state"] == "complete"
    finally:
        release_test_run(run)


def test_failed_launch_cancellation_does_not_free_payload(registry, monkeypatch):
    run = Run(activate=False)
    run.__enter__()
    worker = run.evidence / "worker-prepared.json"
    ownership.atomic_json(
        worker,
        dict(protocol=2, phase="prepared", guard=ownership.identity(), disposed=False),
    )
    original_json = processes.atomic_json

    def write(path, value):
        if path == worker:
            raise OSError(errno.ENOSPC, "injected cancellation full")
        return original_json(path, value)

    try:
        with monkeypatch.context() as patch:
            patch.setattr(processes, "atomic_json", write)
            with pytest.raises(OSError, match="injected cancellation full"):
                run.close()
        assert run.scratch.exists(), "a late bootstrap can still launch"
        assert not ownership.read_json(worker)["disposed"]
        assert worker not in processes._pending_disposals
        assert recover()[0]["status"] == "recovered"
        assert ownership.read_json(worker)["phase"] == "cancelled"
        assert not run.scratch.exists()
    finally:
        release_test_run(run)


@pytest.mark.parametrize("owner_kind", ["active", "legacy", "foreign", "guard"])
def test_recovery_keeps_live_or_unverifiable_owners(registry, owner_kind):
    run = Run(activate=False)
    run.__enter__()
    try:
        if owner_kind != "active":
            run.lease.__exit__(None, None, None)
            run.lease = None
        if owner_kind == "legacy":
            run.record.pop("lease_required")
        if owner_kind == "foreign":
            run.record["owner"]["namespace"] = "foreign-namespace"
        ownership.atomic_json(run.path, run.record)
        if owner_kind == "guard":
            with ownership.run_lease(
                registry / "runs" / (run.id + ".guard.lock")
            ) as acquired:
                assert acquired
                assert recover() == []
        else:
            assert recover() == []
        assert run.scratch.exists()
    finally:
        release_test_run(run)


def test_progress_write_retries_after_payload_frees_space(registry, monkeypatch):
    run = Run()
    run.__enter__()
    (run.scratch / "payload").write_bytes(b"x" * 4096)
    original_json = ownership.atomic_json

    def write(path, value):
        if path == run.path and run.scratch.exists():
            raise OSError(errno.ENOSPC, "injected progress write full")
        return original_json(path, value)

    try:
        with monkeypatch.context() as patch:
            patch.setattr(ownership, "atomic_json", write)
            run.close()
        assert not run.scratch.exists()
        assert ownership.read_json(run.path)["state"] == "complete"
    finally:
        release_test_run(run)


def test_cleanup_error_survives_failed_bookkeeping_and_releases_lease(
    registry, monkeypatch
):
    run = Run()
    run.__enter__()
    original_json = ownership.atomic_json
    original_remove = ownership.remove_tree

    def write(path, value):
        if path == run.path:
            raise OSError(errno.ENOSPC, "injected record write full")
        return original_json(path, value)

    def remove(path, boundary):
        if path == run.scratch:
            raise ownership.CleanupError("injected deletion failure")
        return original_remove(path, boundary)

    try:
        with monkeypatch.context() as patch:
            patch.setattr(ownership, "atomic_json", write)
            patch.setattr(ownership, "remove_tree", remove)
            with pytest.raises(
                ownership.CleanupError, match="injected deletion failure"
            ) as caught:
                run.close()
            assert any(
                "injected record write full" in note for note in caught.value.__notes__
            )
        with ownership.run_lease(registry / "runs" / (run.id + ".lock")) as acquired:
            assert acquired
            with pytest.raises(ownership.CleanupError, match="already cleaning"):
                run.close()
        assert run.scratch.exists()
        assert recover()[0]["status"] == "recovered"
        assert not run.scratch.exists()
    finally:
        release_test_run(run)
