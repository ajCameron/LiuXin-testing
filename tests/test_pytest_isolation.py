"""Keep the lifetime machinery outside application monkeypatches."""

import json
import os
import subprocess
import sys
import time

import pytest

from liuxin_testing import inventory, recover, run_process
from liuxin_testing.ownership import alive


def test_observer_startup_failure_closes_run(tmp_path, monkeypatch):
    monkeypatch.setenv("LIUXIN_TEST_ROOT", str(tmp_path / "registry"))
    monkeypatch.delenv("LIUXIN_TEST_RUN_ID", raising=False)
    code = """import os, pytest
from liuxin_testing import pytest_plugin
def fail(*args, **kwargs):
    raise OSError('observer launch failed')
pytest_plugin.start_process = fail
raise SystemExit(pytest.main(['-c', os.devnull, '-q'], plugins=[pytest_plugin]))
"""
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert result.returncode != 0
    assert "observer launch failed" in result.stderr
    rows = inventory()
    assert rows
    assert all(r["state"] == "complete" and r["scratch_bytes"] == 0 for r in rows)


@pytest.mark.parametrize("real_pressure", [False, True])
def test_budget_uses_real_disk_state(tmp_path, monkeypatch, real_pressure):
    root = tmp_path / "registry"
    monkeypatch.setenv("LIUXIN_TEST_ROOT", str(root))
    monkeypatch.delenv("LIUXIN_TEST_RUN_ID", raising=False)
    monkeypatch.setenv("LIUXIN_TEST_FREE_BYTES", "1")
    monkeypatch.setenv("LIUXIN_TEST_RUN_BYTES", str(1024 * 1024))
    test = tmp_path / "test_disk.py"
    test.write_text(
        "import shutil, time\nfrom types import SimpleNamespace\n"
        "def test_disk(tmp_path, monkeypatch):\n"
        " monkeypatch.setattr(shutil, 'disk_usage', lambda path: SimpleNamespace(free=0))\n"
        + (
            " (tmp_path/'payload').write_bytes(b'x' * (2 * 1024 * 1024))\n"
            if real_pressure
            else ""
        )
        + " time.sleep(2)\n"
    )
    # Run pytest directly: its own watcher must enforce the budget, even without
    # an enclosing CLI guard, and must ignore patched application disk readings.
    result = subprocess.run(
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
        text=True,
        timeout=20,
    )
    assert (result.returncode != 0) is real_pressure, result.stdout + result.stderr
    if real_pressure:
        assert "budget" in result.stdout + result.stderr
    assert all(
        r["state"] == "complete" and r["scratch_bytes"] == 0 for r in inventory()
    )


def test_case_cleanup_waits_for_monkeypatch_finalizers(tmp_path, monkeypatch):
    monkeypatch.setenv("LIUXIN_TEST_ROOT", str(tmp_path / "registry"))
    monkeypatch.delenv("LIUXIN_TEST_RUN_ID", raising=False)
    test = tmp_path / "test_patches.py"
    test.write_text("""import os, tempfile, time
from pathlib import Path
def test_patches(monkeypatch):
    Path(tempfile.mkdtemp()).joinpath('payload').write_text('owned')
    def fake_open(path, flags):
        raise AssertionError('application open shim reached by cleanup')
    monkeypatch.setattr(os, 'open', fake_open)
    monkeypatch.setattr(time, 'sleep', lambda pause: None)
""")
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
        text=True,
        timeout=20,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert all(r["scratch_bytes"] == 0 for r in inventory())


def test_budget_observer_exits_after_abrupt_pytest_parent_exit(tmp_path, monkeypatch):
    root = tmp_path / "registry"
    monkeypatch.setenv("LIUXIN_TEST_ROOT", str(root))
    monkeypatch.delenv("LIUXIN_TEST_RUN_ID", raising=False)
    test = tmp_path / "test_exit.py"
    test.write_text(
        "import os\ndef test_exit(tmp_path):\n (tmp_path/'payload').write_text('owned')\n os._exit(7)\n"
    )
    result = subprocess.run(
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
        timeout=20,
    )
    assert result.returncode == 7
    workers = [
        json.loads(p.read_text()) for p in (root / "evidence").glob("*/worker-*.json")
    ]
    members = [owner for record in workers for owner in record["members"]]
    assert members, "The independently launched observer must be recorded"
    deadline = time.monotonic() + 5
    while any(alive(owner) for owner in members) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not any(alive(owner) for owner in members)
    recover()
    assert all(
        r["state"] == "complete" and r["scratch_bytes"] == 0 for r in inventory()
    )


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux subreaper")
def test_guard_reaps_adopted_children_while_command_still_runs(tmp_path, monkeypatch):
    monkeypatch.setenv("LIUXIN_TEST_ROOT", str(tmp_path / "registry"))
    monkeypatch.delenv("LIUXIN_TEST_RUN_ID", raising=False)
    code = """import subprocess,sys,time,os,json
from pathlib import Path
parent=subprocess.Popen([sys.executable,'-c',
    "import subprocess,sys; p=subprocess.Popen([sys.executable,'-c','import time; time.sleep(.5)']); print(p.pid,flush=True)"],stdout=subprocess.PIPE,text=True)
child=int(parent.stdout.readline())
parent.wait(timeout=5)
end=time.monotonic()+5
while Path(f'/proc/{child}').exists() and time.monotonic()<end:
    time.sleep(.05)
assert not Path(f'/proc/{child}').exists(), 'adopted zombie survived while command was live'
print(json.dumps({'reaped':child}))
"""
    result = run_process(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=10
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(result.stdout)["reaped"] > 0
