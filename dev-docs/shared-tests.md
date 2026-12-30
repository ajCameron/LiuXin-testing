# Shared tests and target adapters

Run `python -m liuxin_testing.contracts --target metadata` in the standalone
metadata environment, and `--target alpha` in the host environment. Each uses only
its installed target and synthetic in-memory fixtures. No checkout imports of
another repository's tests or retained copyrighted corpus are needed.

The additive pilot covers RTF Unicode read/write, body/input preservation,
malformed input, partial title updates, subject modes and missing-value behavior;
EPUB package location, member access, diagnostics and unchanged input/unrelated
members. EPUB OPF field interpretation and host cover rendering are outside this
shared boundary. Existing host and standalone tests remain untouched and continue
to cover their broader write/compatibility contracts.

Adapters normalize container shapes only. Known differences are asserted explicitly:
standalone missing RTF title is None; the host supplies its localized default.
Host subject preference is scoped through use_preferences; standalone uses explicit
RtfOptions. Partial title tests do not assert host subject-field behavior, which is
not identical to the standalone partial-write API. New differences need a test and
an explanation, not broad skips or swallowed assertions.

Add formats only after defining a target-neutral input/output contract, building
synthetic fixtures and proving standalone target isolation. The test helper must
never import LiuXin-alpha merely to test liuxin-metadata.

The host RTF writer permissively inserts metadata even into invalid input; the
standalone bytes writer raises RtfFormatError. The shared malformed-input case explicitly checks both.
