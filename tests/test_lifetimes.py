"""Adversarial lifecycle acceptance with small, disposable payloads."""

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from liuxin_testing import CleanupError, Run, inventory, recover, run_process
from liuxin_testing.ownership import (
    alive,
    atomic_json,
    check_budget,
    remove_tree,
)


@pytest.fixture
def registry(tmp_path, monkeypatch):
    root = tmp_path / "registry"
    monkeypatch.setenv("LIUXIN_TEST_ROOT", str(root))
    monkeypatch.delenv("LIUXIN_TEST_RUN_ID", raising=False)
    monkeypatch.setenv("LIUXIN_TEST_FREE_BYTES", "0")
    return root


def test_run_restores_temp_and_removes_session(registry):
    import tempfile

    before = tempfile.tempdir
    with Run() as run:
        root = run.scratch
        Path(tempfile.mktemp()).write_bytes(b"payload")
        assert Path(tempfile.gettempdir()).is_relative_to(root)
    assert not root.exists()
    assert tempfile.tempdir == before
    assert inventory()[0]["state"] == "complete"


@pytest.mark.parametrize(
    "body",
    [
        'def test_ok(tmp_path): (tmp_path / "blob").write_bytes(b"x")',
        "def test_fail(tmp_path): assert False",
        'import pytest\n@pytest.fixture\ndef broken(tmp_path): raise ValueError("setup")\ndef test_setup(broken): pass',
        'import pytest\n@pytest.fixture\ndef broken(tmp_path):\n yield\n raise ValueError("teardown")\ndef test_teardown(broken): pass',
        'raise RuntimeError("collection")',
        "def test_interrupt(tmp_path): raise KeyboardInterrupt()",
        "import os\ndef test_exit(tmp_path): os._exit(9)",
        'import pytest\ndef test_skip(tmp_path): pytest.skip("expected")',
    ],
)
def test_pytest_exit_paths(registry, tmp_path, body):
    test = tmp_path / "test_synthetic.py"
    test.write_text(body)
    result = run_process(
        [
            sys.executable,
            "-m",
            "pytest",
            "-p",
            "liuxin_testing.pytest_plugin",
            "-c",
            os.devnull,
            "-q",
            str(test),
        ],
        capture_output=True,
    )
    recover()
    assert all(row["scratch_bytes"] == 0 for row in inventory()), result.stdout


@pytest.mark.parametrize("timeout", [None, 5])
@pytest.mark.skipif(
    os.name == "nt", reason="POSIX group assertion; Windows Job tested separately"
)
def test_descendant_dies_even_after_leader_exit(registry, tmp_path, timeout):
    marker = tmp_path / "child.json"
    code = """import subprocess,sys,time
subprocess.Popen([sys.executable, '-c', 'import signal,time,os,json; signal.signal(signal.SIGTERM,signal.SIG_IGN); open(sys.argv[1],"w").write(json.dumps({"pid":os.getpid()})); time.sleep(60)', sys.argv[1]])
from pathlib import Path
end=time.monotonic()+10
while not Path(sys.argv[1]).exists() and time.monotonic()<end: time.sleep(.01)
assert Path(sys.argv[1]).exists()
if sys.argv[2] != 'exit': time.sleep(60)
""".replace("'import signal,time,os,json;", "'import signal,time,os,json,sys;")
    try:
        if timeout:
            with pytest.raises(subprocess.TimeoutExpired):
                run_process(
                    [sys.executable, "-c", code, str(marker), "wait"], timeout=timeout
                )
        else:
            run_process([sys.executable, "-c", code, str(marker), "exit"])
        pid = json.loads(marker.read_text())["pid"]
        import psutil

        assert (
            not psutil.pid_exists(pid)
            or psutil.Process(pid).status() == psutil.STATUS_ZOMBIE
        )
    finally:
        if marker.exists():
            import psutil

            try:
                psutil.Process(json.loads(marker.read_text())["pid"]).kill()
            except psutil.NoSuchProcess:
                pass


def test_recovery_protects_live_owner_and_reused_pid(registry):
    with Run() as run:
        (run.scratch / "keep").write_text("live")
        assert recover() == []
        assert run.scratch.exists()
    with Run(retain=True) as run:
        scratch = run.scratch
    record = json.loads(run.path.read_text())
    record["owner"]["created"] -= 100
    record["retain_until"] = 0
    atomic_json(run.path, record)
    assert recover()[0]["status"] == "recovered"
    assert not scratch.exists()


def test_unrelated_and_linked_paths_preserved(registry, tmp_path):
    other = tmp_path / "important"
    other.mkdir()
    (other / "keep").write_text("keep")
    with pytest.raises(CleanupError):
        remove_tree(other, tmp_path / "registry")
    link = tmp_path / "link"
    try:
        link.symlink_to(other, target_is_directory=True)
    except OSError:
        pytest.skip("Symlink privilege unavailable")
    with pytest.raises(CleanupError):
        remove_tree(link, tmp_path)
    assert (other / "keep").exists()


def test_deletion_failure_is_pending(registry, monkeypatch):
    import liuxin_testing.ownership as module

    run = Run().__enter__()
    real = module.remove_tree

    def fail(*args):
        raise CleanupError("injected held handle")

    monkeypatch.setattr(module, "remove_tree", fail)
    with pytest.raises(CleanupError):
        run.close()
    assert json.loads(run.path.read_text())["state"] == "cleanup-pending"
    monkeypatch.setattr(module, "remove_tree", real)
    real(run.scratch, run.root / "scratch")


def test_budget_rejects_payload(registry, monkeypatch):
    with Run() as run:
        monkeypatch.setenv("LIUXIN_TEST_RUN_BYTES", "10")
        (run.scratch / "payload").write_bytes(b"x" * 11)
        with pytest.raises(CleanupError, match="budget"):
            check_budget(run.root, run.scratch)


@pytest.mark.skipif(
    os.name == "nt",
    reason="POSIX launcher SIGKILL; native Windows termination covered by CI",
)
def test_launcher_kill_guard_stops_writer_and_recovery_removes_scratch(
    registry, tmp_path
):
    ready = tmp_path / "ready.json"
    code = """import json,sys,time
from liuxin_testing import run_process
run_process([sys.executable,'-c', 'import json,sys,time; from liuxin_testing.ownership import identity; open(sys.argv[1],"w").write(json.dumps(identity())); time.sleep(60)',sys.argv[1]])
"""
    parent = subprocess.Popen([sys.executable, "-c", code, str(ready)])
    owner = None
    try:
        end = time.monotonic() + 10
        while not ready.exists() and time.monotonic() < end:
            time.sleep(0.05)
        owner = json.loads(ready.read_text())
        parent.kill()
        parent.wait(timeout=5)
        end = time.monotonic() + 12
        while alive(owner) and time.monotonic() < end:
            time.sleep(0.1)
        assert not alive(owner)
        end = time.monotonic() + 5
        while time.monotonic() < end:
            recover()
            if all(r["scratch_bytes"] == 0 for r in inventory()):
                break
            time.sleep(0.1)
        assert all(r["scratch_bytes"] == 0 for r in inventory())
    finally:
        if parent.poll() is None:
            parent.kill()
            parent.wait()
        if owner and alive(owner):
            import psutil

            psutil.Process(owner["pid"]).kill()


def test_arbitrary_basetemp_is_rejected_without_deletion(registry, tmp_path):
    keep = tmp_path / "important"
    keep.mkdir()
    (keep / "keep").write_text("yes")
    source = tmp_path / "test_base.py"
    source.write_text('def test_base(tmp_path): (tmp_path / "blob").write_bytes(b"x")')
    result = run_process(
        [
            sys.executable,
            "-m",
            "pytest",
            "-p",
            "liuxin_testing.pytest_plugin",
            "-c",
            os.devnull,
            "--basetemp",
            str(keep),
            str(source),
        ],
        capture_output=True,
    )
    assert result.returncode == 4
    assert b"Explicit --basetemp must be inside" in result.stderr
    assert (keep / "keep").exists()


@pytest.mark.skipif(os.name != "nt", reason="Native Windows open-file semantics")
def test_windows_held_file_fails_cleanup_gate(registry):
    run = Run().__enter__()
    target = run.scratch / "held"
    target.write_text("payload")
    process = subprocess.Popen(
        [
            sys.executable,
            "-c",
            'import sys,time; f=open(sys.argv[1],"rb"); print("ready",flush=True); time.sleep(60)',
            str(target),
        ],
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert process.stdout.readline().strip() == "ready"
        with pytest.raises(CleanupError):
            run.close()
        assert json.loads(run.path.read_text())["state"] == "cleanup-pending"
    finally:
        process.kill()
        process.wait(timeout=5)
        process.stdout.close()
        if not run.closed:
            run.close()
        remove_tree(run.scratch, run.root / "scratch")


@pytest.mark.skipif(os.name != "nt", reason="Native Windows Job lifetime")
def test_windows_job_stops_descendant_after_leader_exit(registry, tmp_path):
    marker = tmp_path / "descendant.json"
    program = (
        'import subprocess,sys,time; subprocess.Popen([sys.executable,"-c",'
        '"import json,sys,time; from liuxin_testing.ownership import identity; '
        "open(sys.argv[1], 'w').write(json.dumps(identity())); time.sleep(60)\",sys.argv[1]]); time.sleep(1)"
    )
    owner = None
    try:
        result = run_process([sys.executable, "-c", program, str(marker)], timeout=10)
        assert result.returncode == 0
        owner = json.loads(marker.read_text())
        assert not alive(owner)
    finally:
        if owner and alive(owner):
            import psutil

            psutil.Process(owner["pid"]).kill()


def test_live_lease_overrides_bad_process_observation(registry, monkeypatch):
    import liuxin_testing.ownership as module

    with Run() as run:
        (run.scratch / "keep").write_text("live")
        monkeypatch.setattr(module, "alive", lambda owner: False)
        assert recover() == []
        assert (run.scratch / "keep").exists()


def test_enospc_still_removes_owned_payload(registry):
    import errno

    with pytest.raises(OSError):
        with Run() as run:
            (run.scratch / "payload").write_bytes(b"written-before-failure")
            raise OSError(errno.ENOSPC, "injected disk full")
    assert not run.scratch.exists()


def test_serial_admission_rejects_unrelated_live_run(registry, monkeypatch):
    with Run():
        monkeypatch.delenv("LIUXIN_TEST_RUN_ID")
        with pytest.raises(CleanupError, match="active"):
            with Run():
                pass


def test_explicit_retention_expires_only_after_lease(registry):
    with Run(retain=True) as run:
        (run.scratch / "payload").write_bytes(b"x")
    assert run.scratch.exists()
    row = json.loads(run.path.read_text())
    row["owner"]["created"] -= 100
    atomic_json(run.path, row)
    assert recover() == []
    row["retain_until"] = 0
    atomic_json(run.path, row)
    assert recover()[0]["status"] == "recovered"


@pytest.mark.skipif(os.name == "nt", reason="POSIX signal delivery")
@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGINT])
def test_pytest_signals_clean_session(registry, tmp_path, sig):
    ready = tmp_path / "ready"
    source = tmp_path / "test_signal.py"
    source.write_text(
        "import time\nfrom pathlib import Path\ndef test_signal(tmp_path):\n"
        f' Path({str(ready)!r}).write_text("ready")\n time.sleep(60)\n'
    )
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "pytest",
            "-p",
            "liuxin_testing.pytest_plugin",
            "-c",
            os.devnull,
            "-q",
            str(source),
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        end = time.monotonic() + 10
        while not ready.exists() and time.monotonic() < end:
            time.sleep(0.05)
        assert ready.exists()
        process.send_signal(sig)
        assert process.wait(timeout=10) != 0
        assert all(r["scratch_bytes"] == 0 for r in inventory())
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux subreaper")
def test_detached_orphan_is_reaped_by_guard(registry, tmp_path):
    marker = tmp_path / "detached.json"
    child = 'import json,sys,time; from liuxin_testing.ownership import identity; open(sys.argv[1],"w").write(json.dumps(identity())); time.sleep(60)'
    parent = 'import subprocess,sys; subprocess.Popen([sys.executable,"-c",sys.argv[2],sys.argv[1]],start_new_session=True)'
    try:
        run_process([sys.executable, "-c", parent, str(marker), child], timeout=10)
        if marker.exists():
            assert not alive(json.loads(marker.read_text()))
    finally:
        if marker.exists():
            owner = json.loads(marker.read_text())
            if alive(owner):
                import psutil

                psutil.Process(owner["pid"]).kill()


def test_guard_lease_protects_abandoned_owner(registry):
    from liuxin_testing.ownership import run_lease

    with Run(retain=True) as run:
        (run.scratch / "payload").write_bytes(b"x")
    row = json.loads(run.path.read_text())
    row["owner"]["created"] -= 100
    row["retain_until"] = 0
    atomic_json(run.path, row)
    with run_lease(run.root / "runs" / (run.id + ".guard.lock")) as acquired:
        assert acquired
        assert recover() == []
        assert run.scratch.exists()
    assert recover()[0]["status"] == "recovered"


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux start ticks")
def test_wall_clock_creation_time_changes_do_not_expire_live_owner(
    registry, monkeypatch
):
    import psutil

    from liuxin_testing.ownership import identity

    owner = identity()
    monkeypatch.setattr(psutil.Process, "create_time", lambda self: 0)
    assert alive(owner)


def test_guard_enforces_scratch_budget(registry, monkeypatch):
    monkeypatch.setenv("LIUXIN_TEST_RUN_BYTES", "10000")
    with pytest.raises(CleanupError):
        run_process(
            [
                sys.executable,
                "-c",
                'import tempfile,time; from pathlib import Path; Path(tempfile.mktemp()).write_bytes(b"x"*12000); time.sleep(10)',
            ],
            timeout=15,
        )
    assert all(row["scratch_bytes"] == 0 for row in inventory())


@pytest.mark.parametrize("code", [0, 7])
def test_cleanup_failure_preserves_existing_failed_status(registry, monkeypatch, code):
    import liuxin_testing.ownership as module

    original = module.remove_tree

    def fail(*args):
        raise CleanupError("injected deletion failure")

    monkeypatch.setattr(module, "remove_tree", fail)
    try:
        if code:
            with pytest.warns(RuntimeWarning, match="Cleanup pending"):
                assert (
                    run_process(
                        [sys.executable, "-c", "raise SystemExit(7)"]
                    ).returncode
                    == 7
                )
        else:
            with pytest.raises(CleanupError):
                run_process([sys.executable, "-c", "pass"])
    finally:
        monkeypatch.setattr(module, "remove_tree", original)
        for path in (registry / "scratch").iterdir():
            original(path, registry / "scratch")


def test_parallel_workers_do_not_mutate_callers_temp_environment(registry, monkeypatch):
    import tempfile
    from concurrent.futures import ThreadPoolExecutor

    monkeypatch.setenv("LIUXIN_TEST_ALLOW_PARALLEL", "1")
    before = {
        name: os.environ.get(name)
        for name in ("TMPDIR", "TMP", "TEMP", "LIUXIN_TEST_RUN_ID")
    }
    previous_temp = tempfile.tempdir

    def worker():
        return run_process(
            [sys.executable, "-c", "import tempfile; print(tempfile.mkdtemp())"],
            capture_output=True,
            text=True,
            timeout=10,
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda _: worker(), range(2)))
    assert all(result.returncode == 0 for result in results)
    assert results[0].stdout != results[1].stdout
    assert before == {name: os.environ.get(name) for name in before}
    assert previous_temp == tempfile.tempdir
    assert all(row["scratch_bytes"] == 0 for row in inventory())


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux boot identity")
def test_restart_recovers_old_namespace_without_signalling_reused_group(
    registry, monkeypatch
):
    import liuxin_testing.process as processes

    with Run(retain=True) as run:
        (run.scratch / "payload").write_bytes(b"previous boot")
    row = json.loads(run.path.read_text())
    row["owner"].update(boot="previous-kernel", namespace="previous-namespace")
    row["retain_until"] = 0
    atomic_json(run.path, row)
    atomic_json(
        run.evidence / "worker-reboot.json",
        {
            "guard": row["owner"],
            "host": row["owner"]["host"],
            "disposed": False,
            "pgid": os.getpid(),
            "members": [row["owner"]],
        },
    )

    def refuse(*args):
        raise AssertionError("Never signal a group from a previous boot")

    monkeypatch.setattr(processes, "stop_group", refuse)
    monkeypatch.setattr(processes, "stop_identities", refuse)
    assert recover()[0]["status"] == "recovered"
    assert not run.scratch.exists()
