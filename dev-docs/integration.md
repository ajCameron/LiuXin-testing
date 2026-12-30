# Integration and installation

Install the helper into each testing interpreter, not into application runtime
requirements. Local development:

```sh
python -m pip install -e '../LiuXin-testing[pytest]'
python -m pip install -r requirements-testing.txt
python -m liuxin_testing run -- python -m pytest
```

All 121 pytest configurations (ten roots, 109 independent calibre ports and both
nested Gutenberg packages) load the plugin with `-p liuxin_testing.pytest_plugin`. Do not erase that option in
ad hoc addopts overrides. Installed-artifact runners explicitly pass the plugin,
including with autoload disabled and isolated Python. They require
LIUXIN_TESTING_WHEEL pointing to a built local/pinned helper wheel and install that
wheel into newly created virtualenvs. This must not introduce host application
sources into standalone metadata/SDK or installed-ecosystem environments.

Build a wheel with `python -m pip wheel --no-deps . -w dist`. For installed runs,
set LIUXIN_TESTING_WHEEL to its absolute path. CI uses the local testing-helper
composite action to validate a 40-character `revision` input, checkout that
immutable commit, build the helper wheel, install it and expose the wheel path.
Consumer workflows commit the full helper SHA directly; no repository variable or
package-index release is required. Review and merge the helper PR before its
consumer PRs, and keep the exact SHA when updating a consumer.

Repository specifics:

| Repository | Integration |
| --- | --- |
| alpha | root and embedded Gutenberg plugin; supervised stream/format/verification/long runners; owned benchmark provisioning and maintenance scratch/schema reservations; safe cleaner |
| calibre-plugin-ports | root and standalone port configs explicitly load plugin |
| ecosystem-tests | shared command supervisor; temp environment containment; helper wheel in isolated environments; explicit guard plugin |
| plugins SDK | owned artifact environment; supervised nested commands; helper wheel installed before nested pytest |
| compression | shared pytest policy; existing stricter per-case resource/job limits remain |
| providers | root and nested Gutenberg pytest policies and development dependencies |
| rust | provider_subprocess delegates to shared guard and parent-owned scratch |
| torrent | registered interactive processes with unconditional stop/reap/pipe close |
| metadata | explicit pytest policy; unittest can run through CLI; shared bytes-only contract target |
| testing | own lifecycle tests run under the same policy |

Wrap Cargo, unittest, security fuzzers and reference tools with `liuxin-test run`.
Historical validation scripts preserved in dist/target are evidence; copy/adapt a
script to a managed run before reusing it. Do not rewrite old evidence in place.

Standalone developer scripts can call `supervised_main(main, __file__)` from
their `__main__` block. It re-enters under a guard unless an ancestor already
supervises it; their callable subprocess APIs still use `run_process`. CI wraps
the artifact checks, confidence/file-format lanes and database ratchet explicitly.
The plugin reads parsed early CLI options, then reapplies its unique owned pytest
base after final parsing. `--liuxin-retain-scratch` therefore works in both CLI and
programmatic runs; arbitrary `--basetemp` is rejected before fixture allocation.
