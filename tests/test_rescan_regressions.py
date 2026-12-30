"""Regression coverage for the second cleanup review's shared-helper findings."""

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from liuxin_testing import CleanupError, Run, inventory, recover
from liuxin_testing.ownership import alive, atomic_json


@pytest.fixture
def registry(tmp_path, monkeypatch):
    root = tmp_path / "registry"
    monkeypatch.setenv("LIUXIN_TEST_ROOT", str(root))
    monkeypatch.delenv("LIUXIN_TEST_RUN_ID", raising=False)
    monkeypatch.setenv("LIUXIN_TEST_FREE_BYTES", "0")
    return root


@pytest.mark.parametrize("stage", ["before_spawn", "after_spawn", "after_release"])
def test_guard_death_cannot_leave_a_payload_writer(registry, tmp_path, stage):
    import liuxin_testing

    copied = tmp_path / "copy"
    shutil.copytree(
        Path(liuxin_testing.__file__).parent,
        copied / "liuxin_testing",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    guard = copied / "liuxin_testing/_guard.py"
    source = guard.read_text()
    if stage == "before_spawn":
        needle = "        process = subprocess.Popen(\n"
        replacement = "        os._exit(91)\n" + needle
    elif stage == "after_spawn":
        needle = "        deadline = time.monotonic() + 30\n"
        replacement = "        os._exit(91)\n" + needle
    else:
        needle = "        next_budget = 0\n"
        replacement = (
            "        deadline = time.monotonic() + 5\n"
            '        while not Path(config["command"][-1]).exists() and time.monotonic() < deadline: time.sleep(.01)\n'
            "        os._exit(91)\n" + needle
        )
    assert source.count(needle) == 1
    guard.write_text(source.replace(needle, replacement))
    marker = tmp_path / "payload-writer.json"
    worker = (
        "import json,sys,time;from pathlib import Path;"
        "from liuxin_testing.ownership import identity;"
        "Path(sys.argv[1]).write_text(json.dumps(identity()));time.sleep(30)"
    )
    launcher = """import json,sys
sys.path.insert(0,sys.argv[1])
from liuxin_testing import CleanupError,run_process,inventory
try:run_process([sys.executable,'-c',sys.argv[2],sys.argv[3]],timeout=10)
except CleanupError:pass
else:raise AssertionError('Guard failure was accepted')
print(json.dumps(inventory()))
"""
    result = subprocess.run(
        [sys.executable, "-c", launcher, str(copied), worker, str(marker)],
        capture_output=True,
        text=True,
        timeout=20,
    )
    try:
        assert result.returncode == 0, result.stderr
        rows = json.loads(result.stdout)
        assert all(r["state"] == "complete" and r["scratch_bytes"] == 0 for r in rows)
        if stage == "after_release":
            assert marker.exists()
            assert not alive(json.loads(marker.read_text()))
        else:
            time.sleep(0.2)
            assert not marker.exists()
    finally:
        if marker.exists():
            owner = json.loads(marker.read_text())
            if alive(owner):
                import psutil

                psutil.Process(owner["pid"]).kill()


def test_missing_expected_worker_record_is_pending(registry):
    run = Run().__enter__()
    run.record["workers"] = ["worker-missing.json"]
    with pytest.raises(CleanupError, match="Missing"):
        run.close()
    assert json.loads(run.path.read_text())["state"] == "cleanup-pending"
    assert run.scratch.exists()


def test_closed_retained_run_allows_reuse_and_expires_with_live_creator(registry):
    with Run(retain=True) as retained:
        (retained.scratch / "payload").write_bytes(b"x")
    with Run():
        assert retained.scratch.exists()
    row = json.loads(retained.path.read_text())
    row["retain_until"] = time.time() - 1
    atomic_json(retained.path, row)
    assert alive(row["owner"])
    assert recover()[0]["status"] == "recovered"
    assert not retained.scratch.exists()


def test_external_recovery_does_not_hold_admission_lock(registry, monkeypatch):
    import liuxin_testing.resources as resources

    with Run(retain=True) as old:
        pass
    row = json.loads(old.path.read_text())
    row["retain_until"] = 0
    atomic_json(old.path, row)
    entered, release = threading.Event(), threading.Event()
    original = resources.recover_resources

    def delayed(root, run_id):
        if run_id == old.id:
            entered.set()
            assert release.wait(5)
        else:
            original(root, run_id)

    monkeypatch.setattr(resources, "recover_resources", delayed)
    result = []
    thread = threading.Thread(target=lambda: result.extend(recover()))
    thread.start()
    try:
        assert entered.wait(3)
        started = time.monotonic()
        with Run():
            assert time.monotonic() - started < 2
    finally:
        release.set()
        thread.join(timeout=6)
    assert not thread.is_alive()
    assert result[0]["status"] == "recovered"


def test_external_resource_worker_has_a_hard_deadline(tmp_path, monkeypatch):
    import liuxin_testing.resources as resources

    marker = tmp_path / "owner.json"
    worker = tmp_path / "_resource_worker.py"
    worker.write_text(
        "import json,time\nfrom pathlib import Path\n"
        "from liuxin_testing.ownership import identity\n"
        f"Path({str(marker)!r}).write_text(json.dumps(identity()))\n"
        "time.sleep(30)\n"
    )
    monkeypatch.setattr(resources, "__file__", str(tmp_path / "resources.py"))
    started = time.monotonic()
    with pytest.raises(CleanupError, match="deadline"):
        resources.cleanup_resource(tmp_path / "resource.json")
    assert time.monotonic() - started < 8
    assert not alive(json.loads(marker.read_text()))


def test_programmatic_pytest_can_run_again_after_retention(registry, tmp_path):
    source = tmp_path / "test_repeat.py"
    source.write_text(
        'def test_small(tmp_path): (tmp_path / "blob").write_bytes(b"x")\n'
    )
    code = """import json,sys,time,pytest
from pathlib import Path
from liuxin_testing import inventory,recover
from liuxin_testing.ownership import atomic_json,root_path
args=['-q','-c',sys.argv[1],'-p','liuxin_testing.pytest_plugin',sys.argv[2]]
assert pytest.main([*args,'--liuxin-retain-scratch'])==0
assert pytest.main(args)==0
rows=inventory(); retained=next(r for r in rows if r['state']=='retained')
path=root_path()/'runs'/(retained['id']+'.json')
row=json.loads(path.read_text());row['retain_until']=time.time()-1;atomic_json(path,row)
assert recover()[0]['status']=='recovered'
assert all(r['scratch_bytes']==0 for r in inventory())
"""
    result = subprocess.run(
        [sys.executable, "-c", code, os.devnull, str(source)],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("field", ["host", "namespace"])
def test_expired_foreign_retention_is_not_adopted(registry, field):
    with Run(retain=True) as owned:
        (owned.scratch / "payload").write_bytes(b"x")
    record = json.loads(owned.path.read_text())
    record["retain_until"] = 0
    record["owner"][field] = "foreign-owner"
    atomic_json(owned.path, record)
    assert recover() == []
    assert owned.scratch.exists()


def test_pending_live_writer_still_blocks_serial_admission(registry):
    from liuxin_testing.process import start_process, stop_process

    owned = Run().__enter__()
    writer = start_process([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        with pytest.raises(CleanupError, match="guard"):
            owned.close()
        with pytest.raises(CleanupError, match="Another test run is active"):
            with Run():
                pass
    finally:
        stop_process(writer)
        recover()
    with Run():
        pass
    assert all(r["scratch_bytes"] == 0 for r in inventory())
