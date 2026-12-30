# Artifacts and disk budgets

Defaults: serial top-level runs; 10 GiB scratch per run; 20 GiB total managed
scratch; minimum 10 GiB free on the scratch volume and WSL Windows backing volume.
Set LIUXIN_TEST_ALLOW_PARALLEL=1 only intentionally. Limits are configured in bytes
with LIUXIN_TEST_RUN_BYTES, LIUXIN_TEST_TOTAL_BYTES and LIUXIN_TEST_FREE_BYTES.
LIUXIN_TEST_BACKING_VOLUME overrides WSL's default /mnt/c check. Admission checks
precede allocations; supervised workers recheck once a second. These are monitored
thresholds, not hard quotas: brief overshoot and unrelated writers are possible.

LIUXIN_TEST_ROOT selects the registry; default is the user's state directory
(LOCALAPPDATA on Windows, XDG_STATE_HOME or ~/.local/state on POSIX), not global /tmp.
Keep each operating system's registry separate. Scratch, evidence and ownership
records are distinct directories. Evidence contains identities/outcomes rather than
command environments or credentials. Managed completed evidence expires after
14 days or when its repository exceeds 1 GiB, oldest completed first. Pending/live
records are never pruned. Explicit retained scratch expires after 24 hours and
still counts towards scratch budgets.

Application release files, environments, source snapshots, fixtures and existing
human-selected reports are not managed scratch and are never pruned automatically.
They still consume disk and can prevent admission. Caller-selected structured report
paths are preserved intact. Avoid giant HTML coverage output unless requested; keep
compact logs/JUnit/JSON and put diagnostic bulk under an explicit retention lease.

Benchmark caches and caller-selected reports stay persistent. Disposable named-DB
provisioning and maintenance payloads live in Run scratch; `--keep-provisioned`
requests the same explicit 24-hour lease as other retained diagnostics. Maintenance
PostgreSQL allocations use the shared schema reservation/release API.
