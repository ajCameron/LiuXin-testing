"""Exercise Linux process exit between opening and reading procfs identity."""

import errno
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import psutil
import pytest

from liuxin_testing import ownership
from liuxin_testing.process import descendants


@pytest.fixture
def procfs_exit(monkeypatch):
    if not sys.platform.startswith("linux"):
        pytest.skip("Linux procfs read-after-exit semantics")
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    owner = ownership.identity(child.pid)
    stat = Path(f"/proc/{child.pid}/stat")
    original = Path.read_text
    observed = []

    def read(path, *args, **kwargs):
        if path == stat:
            # Keep the real procfs descriptor open across exit. Linux raises
            # ESRCH on read, rather than ENOENT from opening an absent path.
            with path.open() as stream:
                child.terminate()
                child.wait(timeout=5)
                try:
                    return stream.read()
                except ProcessLookupError as error:
                    observed.append(error.errno)
                    raise
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", read)
    try:
        yield child.pid, owner, observed
    finally:
        if child.poll() is None:
            child.kill()
        child.wait(timeout=5)


def test_identity_normalizes_procfs_read_after_exit(procfs_exit):
    pid, _, observed = procfs_exit
    with pytest.raises(psutil.NoSuchProcess) as caught:
        ownership.identity(pid)
    assert caught.value.pid == pid
    assert observed == [errno.ESRCH]


def test_liveness_recognizes_procfs_read_after_exit(procfs_exit):
    _, owner, observed = procfs_exit
    assert not ownership.alive(owner)
    assert observed == [errno.ESRCH]


def test_descendant_scan_survives_procfs_read_after_exit(procfs_exit):
    pid, _, observed = procfs_exit
    assert pid not in {owner["pid"] for owner in descendants(os.getpid())}
    assert observed == [errno.ESRCH]


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux procfs")
@pytest.mark.parametrize(
    "error_type,number", [(PermissionError, errno.EACCES), (OSError, errno.EIO)]
)
def test_identity_does_not_hide_unrelated_procfs_errors(
    monkeypatch, error_type, number
):
    owner = ownership.identity()
    original = Path.read_text

    def read(path, *args, **kwargs):
        if path == Path(f"/proc/{os.getpid()}/stat"):
            raise error_type(number, "injected procfs failure")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", read)
    with pytest.raises(error_type) as caught:
        ownership.identity()
    assert caught.value.errno == number
    if error_type is PermissionError:
        assert ownership.alive(owner)  # Unknown ownership must prevent deletion.
    else:
        with pytest.raises(OSError, match="injected procfs failure"):
            ownership.alive(owner)


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux procfs")
@pytest.mark.parametrize("returncode", [0, 7])
def test_guard_survives_real_procfs_exit_and_reaps_escaped_writer(
    tmp_path, monkeypatch, returncode
):
    import liuxin_testing

    root = tmp_path / "registry"
    monkeypatch.setenv("LIUXIN_TEST_ROOT", str(root))
    monkeypatch.delenv("LIUXIN_TEST_RUN_ID", raising=False)
    copied = tmp_path / "copy"
    shutil.copytree(
        Path(liuxin_testing.__file__).parent,
        copied / "liuxin_testing",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    victim, writer, hit = (
        tmp_path / name for name in ("victim", "writer.json", "esrch")
    )
    guard = copied / "liuxin_testing/_guard.py"
    instrumentation = f"""
_read_text = Path.read_text
def _read_across_exit(path, *args, **kwargs):
    marker = Path({str(victim)!r})
    hit = Path({str(hit)!r})
    if marker.exists() and not hit.exists():
        pid = int(_read_text(marker))
        if path == Path(f"/proc/{{pid}}/stat"):
            with path.open() as stream:
                os.kill(pid, signal.SIGTERM)
                deadline = time.monotonic() + 5
                while path.exists():
                    if time.monotonic() > deadline:
                        raise RuntimeError("victim was not reaped")
                    time.sleep(.01)
                try:
                    return stream.read()
                except ProcessLookupError as error:
                    hit.write_text(str(error.errno))
                    raise
    return _read_text(path, *args, **kwargs)
Path.read_text = _read_across_exit
"""
    guard.write_text(
        guard.read_text().replace("\ndef main():", instrumentation + "\ndef main():")
    )
    writer_code = """import json,os,sys,time
from pathlib import Path
from liuxin_testing.ownership import identity
Path(sys.argv[1]).write_text(json.dumps(identity()))
payload = Path(os.environ['TMPDIR']) / 'active-writer'
while True:
 payload.write_bytes(b'x' * 4096)
 time.sleep(.02)
"""
    command = """import subprocess,sys,time
from pathlib import Path
writer=subprocess.Popen([sys.executable,'-c',sys.argv[1],sys.argv[2]],start_new_session=True)
deadline=time.monotonic()+5
while not Path(sys.argv[2]).exists():
 assert time.monotonic()<deadline
 time.sleep(.01)
victim=subprocess.Popen([sys.executable,'-c','import time;time.sleep(30)'])
Path(sys.argv[3]).write_text(str(victim.pid))
victim.wait(timeout=10)
time.sleep(.2)
raise SystemExit(int(sys.argv[4]))
"""
    launcher = """import json,sys
sys.path.insert(0,sys.argv[1])
from liuxin_testing import inventory,run_process
result=run_process([sys.executable,'-c',*sys.argv[2:]],timeout=15)
print(json.dumps({'returncode':result.returncode,'runs':inventory()}))
"""
    try:
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                launcher,
                str(copied),
                command,
                writer_code,
                str(writer),
                str(victim),
                str(returncode),
            ],
            capture_output=True,
            text=True,
            timeout=25,
        )
        assert hit.read_text() == str(errno.ESRCH)
        assert result.returncode == 0, result.stdout + result.stderr
        output = json.loads(result.stdout)
        assert output["returncode"] == returncode
        assert output["runs"]
        assert all(
            r["state"] == "complete" and r["scratch_bytes"] == 0 for r in output["runs"]
        )
        assert not ownership.alive(json.loads(writer.read_text()))
    finally:
        # A failed regression must still clean up only the worker it recorded.
        if writer.exists():
            owner = json.loads(writer.read_text())
            if ownership.alive(owner):
                psutil.Process(owner["pid"]).kill()
                deadline = time.monotonic() + 5
                while ownership.alive(owner) and time.monotonic() < deadline:
                    time.sleep(0.01)
