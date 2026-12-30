# Ownership, supervision and recovery

POSIX workers have a dedicated process group. Linux guards also become child
subreapers so detached orphan descendants remain discoverable and can be stopped.
Other POSIX platforms require explicit registration of detached services. Supervised
commands first start a bootstrap which records its identity under a launch lease.
It cannot execute the command until the guard grants release. Cancellation uses
that same lease, so a delayed bootstrap cannot overwrite cancellation or start
after recovery. Missing expected worker records leave cleanup pending.

On Windows the waiting bootstrap uses the real interpreter with its original
virtualenv preserved, bypassing the venv redirector. It joins the kill-on-close
Job before release, so every user-command descendant inherits containment. Direct
interactive fixtures still start suspended, join their Job, then resume.
Shutdown handles descendants even
when the leader exits first, waits up to five seconds gracefully, then escalates.
Interactive fixtures must pair every `start_process` with `stop_process`, including
when a polite shutdown RPC or stdin write fails.

`run_process` launches an independent guard which monitors parent identity, command
deadline and disk budget. If the launcher disappears the guard stops its writers.
Separate OS-held owner and guard leases prevent startup/recovery races. Linux
identity uses boot UUID and kernel start ticks, so wall-clock corrections do not
expire a live owner. Foreign live PID namespaces are retained for review. A changed local boot UUID
proves old kernel processes are gone, so recovery does not signal their possibly
reused process-group numbers.
Closed retained runs are eligible for expiry even while their local creator
process lives; repeated Run/pytest.main use does not count them as active tests.
Foreign identities remain protected.

Records survive SIGKILL/os._exit and VM restart; recovery stops verified registered
writers before deleting scratch. A process group without a live identity anchor,
foreign-host ownership, inaccessible identity, live guard, linked path or mount
boundary is retained for review. Process names are never evidence of ownership.

Direct pytest provides collection/session containment and SIGTERM handling. Use
`liuxin-test run -- ...` for parent-death supervision and continuous disk monitoring,
including unittest, Cargo, benchmarks and scripts. Programs deliberately detaching
from the supervised group need explicit `start_process` registration; this tool is
not a hostile-code sandbox. OS process limits, hard filesystem quotas and stopping
an entire VM are outside its contract.

Explicit `--basetemp` must be a child of an existing managed scratch root; arbitrary
paths are rejected before pytest can empty them. Each pytest session allocates its
own unique base within that root's ownership system, avoiding accidental collisions.
Runtime fixture overrides remain the fixture's responsibility. No automatic cleaner
adopts old paths merely because their names look like test scratch.

External PostgreSQL recovery runs only against LIUXIN_TEST_POSTGRES_URL, checking
server/database identity and the schema marker. An unavailable service leaves a
cleanup-pending record. Never substitute a production connection to clear it.

External cleanup runs outside the registry-wide admission lock, under per-run
owner/guard leases. PostgreSQL uses a two-second connect timeout, one-second lock
timeout and two-second statement timeout. A separately contained resource worker
has a five-second operation deadline (plus bounded process disposal), covering
DNS/socket stalls as well as SQL waits. Failure preserves the reservation for retry.
