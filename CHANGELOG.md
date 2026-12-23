# Changelog

Notable changes to OpenBot Echo. Dates use the public release. This file does not rebuild the checkpoint history. See [docs/checkpoints.md](docs/checkpoints.md) for a short index of decisions that shipped in v1.0.0.

## 1.2.1

Agent states are now global. The panel layout, the installer options, the Ombro driver, and the dependencies are the same as in 1.2.0.

### Fixed

- Agents on the panel no longer look asleep while they work in another channel or in a private chat. The selected channel still defines who is on the panel. Working and waiting now count in any channel or private chat, only for those agents. Links between agents still come only from the selected channel.
- A question counts as waiting only while the turn that asked it is running, so a question left by a finished turn does not ask for attention.

## 1.2.0

CPU and RAM of this Mac on the panel. The installer options, the Ombro driver, and the dependencies are the same as in 1.1.0.

### Added

- CPU and RAM of this Mac in the center of the channel bar, refreshed about once a second: green below 60%, yellow from 60%, red from 85%. A value that cannot be read shows a dash. No new dependency, option, or permission.

### Changed

- The header is shorter and the channel bar is taller, in the orbit and in the grid. The area of the Mascotinhos does not move.
- With someone waiting, the summary drops the word "agentes" when it would reach the RAM indicator.

## 1.1.0

Maintenance release with one new command option. The panel, the installer options, the Ombro driver, and the dependencies are the same as in 1.0.0.

### Added

- Quality workflow on macOS arm64 with Python 3.14.7: a pinned Ombro driver, the exact test inventory of `ci/expected.json` with no unexpected skips, static checks, and informative coverage. Runs on pushes to `main` and `maintenance/**`, and on pull requests that target those branches. See [docs/ci.md](docs/ci.md). One installer test now checks the prerequisite text in the published README and `docs/install.md`.
- `echoctl status --verbose` shows the last recorded event of each quota provider. It is history from the log, not the current state.
- Contract tests that pin the parts of the OpenBot SQLite schema that Echo reads.
- Release history, compatibility notes, and guidance to update or return to an earlier version in `docs/`.

### Changed

- The four quota collectors now share `echo_usage_base.py` instead of depending on the Grok collector. Limits, timeouts, messages, and cards are the same.
- `echo_demo.py` keeps the preview and direct USB commands. Drawing, the view, and the panel driver now live in `echo_draw.py`, `echo_view.py`, and `echo_screen.py`, with no import cycle. Pictures and commands are the same.
- The read-only OpenBot query now lives in `echo_openbot.py`. `echo_observer.py` keeps the Claude session check and its commands, and the service no longer loads it. Queries, limits, and commands are the same.
- Timing tests for capture and Mascotinhos no longer depend on machine speed.

### Fixed

- A running turn with a missing or non-text id makes the reading unavailable instead of showing a wrong count.
- Agent and channel names that are not text are ignored.
- The Codex child process gets a chance to exit on end of input before Echo terminates it.
- A request to reload the source stays visible to the service until the session ends.

Not in this version: Claude Code quota, native approval cards, a celebration pose, a quota alert, and the 3.5 inch panel.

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
