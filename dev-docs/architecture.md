# Architecture and APIs

`ownership.Run` allocates a UUID, private scratch, separate evidence and an atomic
JSON ownership record before work starts. Records progress through `running`,
`cleaning`, `complete`, `retained` or `cleanup-pending`. Process identity includes
PID, creation time and host/OS; no PID-only reclamation is allowed. Atomic writes
use flush/fsync and replacement. Registry admission/recovery uses a filesystem lock.

`with Run() as run:` owns Python temporary files, TMPDIR/TMP/TEMP, application
scratch/config/cache and pytest paths. Save intentional results outside scratch.
`run.environment(existing_env)` supplies owned paths to children. The subprocess
helper uses `Run(activate=False)` so parallel worker calls do not alter the caller's
process-global environment or tempfile cache. Active Run contexts also suppress
bytecode writes in the current interpreter and restore its prior setting on close. Each nested run
gets independent records and unique scratch. `run_process(command, timeout=...)`
returns a `subprocess.CompletedProcess`, supports check/capture/text/input, and
adds a guard that disposes descendants and survives launcher loss. Captured output
is limited to 8 MiB per stream; use an explicit report file for larger structured
results. `start_process`/`stop_process` and `owned_process` support interactive
fixtures with registered children and unconditional bounded shutdown.

The explicitly loaded pytest plugin starts before initial conftest collection,
redirects standard tempfile caching as well as environment variables, removes
per-test directories after fixture finalizers, and closes session scratch after
pytest unconfigure callbacks. Deletion failure fails the cleanup gate. Existing
nonzero command outcomes are preserved when later cleanup also fails; the run
record keeps the outstanding failure.

The CLI exposes `run`, `inventory`, `recover`, and `clean --dry-run`. `clean` acts
only on managed records, never on wildcard pytest directories. Normal result codes
are forwarded; timeout is 124, cancellation 130, and cleanup/budget failure 74.

PostgreSQL `resources.postgres_schema()` creates a run-specific schema and a separate reservation-marker namespace
transactionally. `new_postgres_schema()` reserves a fresh name without creating
the target, preserving schema-creation tests and leaving catalogue contents intact. Recovery requires the configured test URL, matching database
identity and exact marker. Credentials are never persisted. No generic database
prefix scanning is permitted.

Launch registration and cancellation are serialized by a worker-specific lease.
The bootstrap registers itself before the guard can grant command execution;
Windows registers the actual interpreter rather than its virtualenv redirector.
Expected worker filenames are persisted in the run record before guard launch, so
missing evidence cannot silently become a successful cleanup result. External
resource workers have independent deadlines and do not hold the admission lock.
