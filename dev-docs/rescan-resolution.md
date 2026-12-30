# Second-review repairs — 2026-12-29

All six findings from the host's second cleanup review are repaired locally.
Original evidence remains a historical snapshot; this page describes the follow-up.

| Finding | Repair | Regression evidence |
| --- | --- | --- |
| RS-01 | A bootstrap registers before command release; launch and cancellation share a lease; missing expected records stay pending. Native Windows uses the real interpreter with its virtualenv preserved, then assigns its Job before release. | Forced guard exits before spawn, after spawn and after release; missing evidence; Windows descendants/held files; original lifecycle suite. |
| RS-02 | Both nested Gutenberg configs load the plugin and declare no retention; their test requirements and instructions are explicit. Inventory now covers 121 configs. | Success/failure with actual explicit configs and ordinary discovery from copied package-root configs. |
| RS-03 | Provisioned benchmark copies and maintenance scratch belong to Run; retained copies get a 24-hour lease; PostgreSQL schemas use shared reservation/release. | Provisioning success, retention and abrupt recovery; maintenance main success/failure; real SQLite/PostgreSQL failure cleanup and actual abrupt PostgreSQL benchmark recovery. |
| RS-04 | Stream/format APIs use run_process; artifact verification owns its temp environment and commands; standalone entry points self-supervise; CI wraps every identified lane. | Cancellation of both real runner implementations; CI contract; host verification/long-runner regressions. |
| RS-05 | Connect/lock/statement timeouts plus a five-second contained resource-worker operation deadline; recovery uses per-run leases outside the admission lock. | Locked schema retry, unreachable connection, injected blocking worker and admission during another run's external recovery. |
| RS-06 | Closed local retained runs no longer block admission or require creator exit for expiry; foreign owners remain protected. Parsed early pytest options are honored, and owned paths are reapplied after final parsing. | Repeated Run and pytest.main use, actual retention flag, expired foreign records, arbitrary basetemp with a real test rather than collection only. |

Final helper acceptance: **42 passed / 2 skipped on Linux**, **35 passed / 9 skipped
on native Windows**. The host checks passed **114 tests**. A disposable PostgreSQL
cluster passed **19 tests**, including the two new cleanup cases; those two also
passed again after moving to the database suite so the existing PostgreSQL CI lane
executes them. All probe servers/writers and scratch payloads were disposed.

The full maintenance workload currently encounters the host's existing
`CatalogueOwnedError` when it constructs a second Core owner. Core code was not
changed: both SQLite and PostgreSQL failure exits preserved reports and cleaned
payloads; an abrupt PostgreSQL exit was also recovered. Controlled normal/failure
main tests verify the allocation boundary independently of that workload issue.

No commits or publication occurred. The immutable helper/workflow CI pins, macOS
execution, full native/application/long-soak runs and conservative retention of
legacy artifacts remain as previously documented. Portable final evidence and
additional package/consumer verification live in the host's architectural review
`test-artifact-cleanup-rescan-fixes-2026-12-29.md` and its linked JSON record.

## Linux procfs exit race — 2026-12-30

Integration CI exposed ESRCH when an inspected process exits after its procfs stat
file is opened but before it is read. Normalize only ENOENT/ESRCH from that stat
read to `psutil.NoSuchProcess`; liveness and descendant snapshots can then treat
it as an ordinary exit. Permission errors and other I/O errors remain failures.

`tests/test_process_exit_races.py` reproduces the kernel behavior using real open
procfs descriptors. Guard-level regressions force that race while a separate,
escaped process keeps writing: normal and nonzero command exit codes survive,
the writer is stopped, and scratch is removed. Negative tests preserve the
fail-closed treatment of permission and unexpected I/O errors. Five regressions
failed against the prior implementation; all seven passed after the repair.

## Full-suite integration follow-up (2026-12-30)

Application tests monkeypatch shared standard-library functions, including
`os.open`, `os.name`, `time.sleep` and `shutil.disk_usage`. Per-case scratch is now
removed by the outer teardown hook after fixture finalizers restore those
functions. A separate owned Python observer reads real disk budgets; test fakes
cannot trigger or hide a real budget violation. Its stdin lifetime stops it on
parent death, and cleanup callbacks are registered before startup/handshake.

The POSIX guard reaps adopted descendants while the primary command is still
running, leaving the command leader to `Popen`. This prevents a terminated child
from remaining visible as a zombie until the entire pytest session exits.

Local Linux validation: 55 passed, two Windows-only skips; Ruff and wheel/sdist
build passed. Regressions cover patched OS teardown, fake and actual disk pressure,
observer startup failure and abrupt parent exit, and reaping during a live command.
Host focused teardown/process cases passed 133 tests, and explicit/implicit
retention checks passed 14 including xdist. Platform CI remains required.

## Disk-full lifecycle follow-up (2026-12-30)

Injected ENOSPC exposed partial-admission leases and payloads left behind when
lifecycle records could not be written. Failed admission now cleans its partial
allocation, even with retention requested. Closing releases its lease on every
exit and remains retryable. A failed progress record no longer prevents physical
cleanup; final evidence still must persist before success is reported.

Worker disposal distinguishes a failed evidence write after verified shutdown
from an unsafe or incomplete shutdown. Close and recovery can free payload first,
then retry that final write. Interactive shutdown remembers failed disposal writes
in the owning process until they succeed. Prepared-launch cancellation remains
mandatory before deletion, so a late bootstrap cannot execute against deleted
scratch. Live owner/guard leases, legacy records and foreign namespaces retain
their conservative protections. New records declare their mandatory owner lease,
allowing recovery after a failed final write even while the creator PID lives.

Twenty-two focused cases cover admission stages and retention, progress/final
record failures, close and recovery retries, interactive and abandoned workers,
persistent I/O errors, launch cancellation, ownership protections and preservation
of the primary cleanup error. The original implementation failed the five initial
admission/close reproductions, then two further worker/recovery cases. All 22 now
pass locally. The complete final suite and platform CI are recorded in the host
integration evidence; previous platform results do not certify these new changes.

Final Linux/Python 3.14 acceptance: **77 passed, two Windows-only skips**.
The post-run verifier reports one completed outer run and worker, zero scratch
bytes, zero recorded live processes and no problems. Ruff passed.
