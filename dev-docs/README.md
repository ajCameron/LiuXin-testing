# Developer documentation

This repository owns reusable test methods and portable test contracts. The
`LiuXin-alpha-ecosystem-tests` repository continues to own release admission,
package inventories, lock files and installed-ecosystem orchestration.

- [Second-review repairs and acceptance](rescan-resolution.md)
- [Architecture and APIs](architecture.md)
- [Ownership, supervision and crash recovery](ownership.md)
- [Artifacts and disk budgets](artifacts.md)
- [Installation, repository integration and CI](integration.md)
- [Shared metadata tests and adapters](shared-tests.md)
- [Troubleshooting and legacy cleanup](troubleshooting.md)
- [Audit resolution and validation](audit-resolution.md)
- [Integrated pytest configuration inventory](configuration-inventory.txt)

Local wheel/editable installs work without a package-index release. CI consumers
use a full repository commit SHA in the testing-helper action. Merge the helper
PR before consumer PRs; see the integration guide for the installation path.
