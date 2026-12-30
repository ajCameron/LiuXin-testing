# Test-artifact audit resolution — 2026-12-29

This is the original implementation snapshot. See [the second-review repairs](rescan-resolution.md)
for the six subsequently found gaps, their fixes, 121-config coverage and final acceptance.

Implementation is present in the ten local repositories; no commits, pushes,
package-index publication or system-wide installation were performed. This is
targeted acceptance, not a claim that every application suite/platform was run.

| Finding | Repair | Acceptance |
| --- | --- | --- |
| TA-01 | Core torture delegates to owned subprocess supervision; explicit artifact basetemp removed | real synthetic pytest session/cache through run_cell; shared cancellation/parent-death tests |
| TA-02 | ecosystem command uses shared graceful/forced group disposal regardless of leader exit | ecosystem command regression; uncooperative descendant and detached-orphan tests |
| TA-03 | parent-owned per-command scratch, tempfile/environment propagation, explicit helper in artifact environments | nested pytest/stdlib payload probes; Rust helper regression; SDK and ecosystem install checks |
| TA-04 | stable identities, owner/guard OS leases, startup recovery; PostgreSQL reservation namespaces | launcher kill/recovery, clock-change and lease races; real disposable PostgreSQL abrupt-exit recovery and wrong-database refusal |
| TA-05 | explicit shared plugin in 119 configs; default none; session/base cleanup after unconfigure | pass/fail/collection/setup/teardown/skip/interrupt/abrupt-exit cases; explicit basetemp confinement and retention expiry |
| TA-06 | bounded verified removal, unsuccessful cleanup gate, pending records, original failed status preserved | injected deletion failure; native Windows held-open file; failing/successful command status regression |
| TA-07 | global wildcard cleaner removed; aggressive option rejected; registered recovery only | live owner/guard protection, PID reuse, namespace/link confinement, cleaner regression |
| TA-08 | registered torrent processes, unconditional stop/reap/pipe close, startup error cleanup | actual seed fixture with inert uncooperative worker, plus torrent unit coverage |
| TA-09 | 10 GiB/run, 20 GiB total, 10 GiB free floor incl. WSL backing volume; managed evidence TTL/quota | admission, live watchdog, injected ENOSPC and explicit debug retention tests |

The shared suite passed **30 Linux tests** (two Windows-only skips), **24 native
Windows tests** (eight platform/privilege skips), and six selected checks under
Python 3.12. A supplementary four-case identity/recovery rerun also passed, including a
simulated reboot into a new PID namespace without signalling reused group IDs.
Source syntax was also parsed with Python 3.11's grammar. CI defines
Python 3.11/3.14 on Linux, Windows and macOS; macOS was not available locally.

Repository checks: 69 ecosystem tests across offline and real build/install runs;
39 metadata tests plus 143 unittest subtests; 98 SDK tests; four Rust subprocess
tests; four compression harness tests; 11 provider tests; 35 text-diff port tests;
46 torrent tests including the repaired seed fixture; **87 focused host runner,
metadata and workflow tests**; and **17 live host PostgreSQL tests** against a fresh
UTF-8 cluster on a private Unix socket. The cluster and its writers were stopped,
and its data lived under owned scratch. No existing database was contacted.

PostgreSQL reservation ownership was applied to the audited Core fixture and 16
additional fixture modules, listed in [the inventory](postgres-fixture-inventory.txt).
The separate marker namespace permits tests to create/drop their target schema
without adding hidden tables to the catalogue under test. Unavailable or mismatched
databases remain pending; credentials are never saved.

## Remaining rollout limits

- CI requires a real immutable `LIUXIN_TESTING_REF` commit after this new repository
  is committed/pushed. Reusable ecosystem workflow consumers also need the revised
  ecosystem commit adopted through their normal pin update. No moving/fictitious
  pin was substituted, and remote CI was not run.
- Two legacy scratch candidates totaling **23,552,030 bytes** were inventoried and
  retained. All 38 files passed native Windows exclusive-open checks, but protected
  WSL `systemd --user`/`sd-pam` processes prevented a complete open-file inventory;
  passwordless root inspection was unavailable. No old artifacts were deleted.
- Full application/native-engine/long-soak suites were not run. Existing compression
  CPU/memory limits were preserved. Native Windows Ctrl-C/power loss and actual VM
  power-off/disk exhaustion were not induced; those cases rely on the ownership/
  recovery contract and the tested abrupt-exit/ENOSPC substitutes.
- Explicit user report/release/build-cache paths are preserved. Managed evidence
  quota applies only to this tool's records, not historical mixed dist/target trees.
  Unsupported deliberate detachment on non-Linux POSIX requires explicit process
  registration. These tools are cooperative test lifetimes, not a hostile sandbox.

Portable acceptance and source hashes are retained in the host repository under
`dev-docs/architectural_reviews/evidence/test-artifact-cleanup-implementation-2026-12-29.json`.
Detailed logs, the disposable PostgreSQL harness, native Windows probe, built helper
wheel and conservative legacy inventory are under the host's ignored
`working-memory/test-results/test-cleanup-implementation-20261229/` directory.

The final helper wheel was installed into a disposable interpreter with the host
application absent; isolated Python and explicit pytest plugin loading passed.
