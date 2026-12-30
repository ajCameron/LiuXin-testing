# Troubleshooting and legacy cleanup

A missing-plugin startup error means the testing interpreter needs the local/pinned
helper installed. Do not disable the plugin to turn the run green. An arbitrary
basetemp error means remove that argument or allocate it under a Run first.

Use `liuxin-test inventory` to inspect state and bytes, `clean --dry-run` to see
eligible abandoned runs, and `recover` to reclaim only verified ownership. A green
test count with cleanup-pending is not a green run. Stop owned writers/close Windows
handles, restore the configured disposable database if needed, then retry recovery.
Never remove a lock because its PID number looks old; identity includes creation time.

Legacy inventory is deliberately separate. For each old path record the exact path,
size, originating command/evidence and why it is scratch; verify inactivity in both
Windows and WSL before deletion. Preserve mixed dist/target directories, release
wheels, virtualenvs, source snapshots, reports and anything ambiguous. The retired
alpha --aggressive option fails instead of globally deleting pytest-of-* trees.
The documented legacy candidates have no reliable registry ownership; their review
must not be bypassed by renaming them into a managed directory.
