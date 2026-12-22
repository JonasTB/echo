# Changelog

Notable changes to OpenBot Echo. Dates use the public release. This file does not rebuild the checkpoint history. See [docs/checkpoints.md](docs/checkpoints.md) for a short index of decisions that shipped in v1.0.0.

## Unreleased

Maintenance after v1.0.0. Record each accepted change here, under a heading, before it is published.

### Added

- Quality workflow on macOS arm64 with Python 3.14.7: a pinned Ombro driver, 565 discovered tests with no unexpected skips, static checks, and informative coverage. Runs only on pushes to `maintenance/cp025`. See [docs/ci.md](docs/ci.md). One installer test now checks the prerequisite text in the published README and `docs/install.md`.

### Changed

- The four quota collectors now share `echo_usage_base.py` instead of depending on the Grok collector. Limits, timeouts, messages, and cards are the same.

### Fixed

## 1.0.0

First stable release. Local read-only monitor for one TURZX 5.2 inch panel.

- Orbital Mission Control with Mascotinhos 0.2.0.
- Working, waiting, quiet unknown, decorative doze, and a still pose when the source is missing.
- Provider Usage for Grok, Codex, OpenCode Go, and Antigravity.
- Per-user LaunchAgent, `echoctl`, and rollback on a failed install.
- Optional local identities, kept out of the repository.
- Waits stay at 1, 2, 4, then 5 seconds, and a long absence no longer crashes the process.

Not in this version: Claude Code quota, a celebration pose, a quota alert, and the 3.5 inch panel.

The notes above are the official v1.0.0 release notes. The commits already on the public repository before this tag stay as they are.
