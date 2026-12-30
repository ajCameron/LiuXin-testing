# LiuXin-testing

Development-only test ownership, subprocess supervision and shared format contracts.
Python 3.11+; GPL-3.0-only. No application is imported by the lifecycle tooling.

Install in the interpreter that runs your tests:

```sh
python -m pip install -e '../LiuXin-testing[pytest]'
python -m liuxin_testing run -- python -m pytest
python -m liuxin_testing inventory
python -m liuxin_testing recover
```

Every integrated checkout explicitly loads `liuxin_testing.pytest_plugin`; this also
works with `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`. A missing helper fails at startup.
`requirements-testing.txt` pins the helper separately from application dependencies.

Scratch is deleted on success and failure. Use `--liuxin-retain-scratch` for an
explicit 24-hour debugging lease. Release artifacts and requested report paths are
not scratch. Abrupt process/VM death is recovered at the next startup; a dead VM
cannot run exit hooks.

Start with [dev-docs](dev-docs/README.md), especially the
[integration guide](dev-docs/integration.md) and [operational limits](dev-docs/ownership.md).
