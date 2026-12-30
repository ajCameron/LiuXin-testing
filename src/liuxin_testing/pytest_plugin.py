"""Explicit pytest plugin: load with -p even when autoload is disabled."""

from __future__ import annotations

import _thread
import signal
import tempfile
import threading
import uuid
from pathlib import Path

import pytest

from .ownership import CleanupError, Run, check_budget, remove_tree

_RUN = pytest.StashKey[Run]()
_CASE = pytest.StashKey[Path]()
_ERRORS = pytest.StashKey[list]()


def pytest_addoption(parser):
    group = parser.getgroup("liuxin-testing")
    group.addoption(
        "--liuxin-retain-scratch",
        action="store_true",
        help="Retain this run for at most 24 hours",
    )


def _start(config, options=None):
    if _RUN in config.stash:
        return
    options = config.option if options is None else options
    run = Run(
        repo=config.rootpath,
        retain=bool(getattr(options, "liuxin_retain_scratch", False)),
    )
    run.__enter__()
    config.stash[_RUN] = run
    config.stash[_ERRORS] = []
    old_base = getattr(options, "basetemp", None)
    # Never silently take ownership of an arbitrary user directory. Pytest would
    # otherwise delete it before use. Managed child paths are safe to replace.
    if old_base:
        candidate = Path(old_base).absolute()
        ancestor = run.previous.get("LIUXIN_TEST_SCRATCH")
        admitted = [run.scratch] + ([Path(ancestor)] if ancestor else [])
        if not any(candidate.is_relative_to(p) and candidate != p for p in admitted):
            run.close()
            raise pytest.UsageError(
                "Explicit --basetemp must be inside LIUXIN_TEST_SCRATCH; omit it for automatic ownership"
            )
    _configure_paths(config, run)
    stopped = threading.Event()

    def monitor():
        while not stopped.wait(1):
            try:
                check_budget(run.root, run.scratch, run.bounds)
            except (CleanupError, OSError) as error:
                if not stopped.is_set():
                    config.stash[_ERRORS].append(str(error))
                    _thread.interrupt_main()
                return

    watcher = threading.Thread(target=monitor, name="liuxin-test-budget", daemon=True)
    watcher.start()
    old_handler = signal.getsignal(signal.SIGTERM)

    def interrupt(number, frame):
        raise KeyboardInterrupt("Test run terminated")

    signal.signal(signal.SIGTERM, interrupt)

    def finish():
        stopped.set()
        watcher.join(timeout=2)
        signal.signal(signal.SIGTERM, old_handler)
        run.record["gate_errors"] = list(config.stash[_ERRORS])
        run.close()
        if config.stash[_ERRORS]:
            raise CleanupError("; ".join(config.stash[_ERRORS]))

    config.add_cleanup(finish)


def _configure_paths(config, run):
    config.option.basetemp = str(run.scratch / "pytest")
    config._inicache["tmp_path_retention_policy"] = "all" if run.retain else "none"
    config._inicache["tmp_path_retention_count"] = 0
    config._inicache["cache_dir"] = str(run.scratch / "pytest-cache")


@pytest.hookimpl(tryfirst=True)
def pytest_load_initial_conftests(early_config, parser, args):
    _start(early_config, early_config.known_args_namespace)


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config):
    # Fallback for programmatic pytest.main(plugins=[...]). Repo addopts loads
    # this before conftest imports so module-level tempfile calls are contained.
    _start(config)
    # The final CLI parse can replace early config.option values. Restore our
    # unique owned base before pytest's temp factory or any test can use it.
    _configure_paths(config, config.stash[_RUN])


@pytest.fixture(autouse=True)
def _liuxin_tempfiles(request, tmp_path, tmp_path_factory, monkeypatch):
    base = tmp_path_factory.getbasetemp().resolve()
    if tmp_path.resolve().is_relative_to(base) and tmp_path.resolve() != base:
        request.node.stash[_CASE] = tmp_path
    directory = request.config.stash[_RUN].scratch / "cases" / uuid.uuid4().hex
    directory.mkdir(parents=True)
    monkeypatch.setattr(tempfile, "tempdir", str(directory))
    for name in ("TMPDIR", "TMP", "TEMP"):
        monkeypatch.setenv(name, str(directory))
    yield
    if not request.config.stash[_RUN].retain:
        remove_tree(directory, request.config.stash[_RUN].scratch)


@pytest.hookimpl(hookwrapper=True, tryfirst=True)
def pytest_runtest_teardown(item):
    yield
    path = item.stash.get(_CASE, None)
    run = item.config.stash[_RUN]
    if path and not run.retain:
        try:
            remove_tree(path, run.scratch)
        except CleanupError as error:
            item.config.stash[_ERRORS].append(str(error))
            raise


def pytest_sessionfinish(session, exitstatus):
    session.config.stash[_RUN].record["returncode"] = int(exitstatus)
    if session.config.stash.get(_ERRORS, []) and not session.exitstatus:
        session.exitstatus = pytest.ExitCode.TESTS_FAILED
