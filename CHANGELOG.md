<!--
SPDX-License-Identifier: BSD-3-Clause
Copyright (c) 2026 Gaurav Mishra and Gemini 4 family.
-->

# Changelog

All notable changes to **vault-notes** are documented in this file.

---

## [2.0.0] - 2026-12-24

### Added
- **Dedicated Workspace Panes:** Split the UI into three full-height top-level tabs (**Capture & Search**, **Tasks (N)**, and **Notes and others**) so long task lists stay uncluttered.
- **Version Status Bar:** Added a permanent bottom-right status bar showing `v2.0.0 (<5-char git sha>)`.
- **STDOUT Logging:** Added structured console-only logging (`sys.stdout`, no log files) across startup, unlock/lock, and lifecycle events.
- **Easy Startup & KDE Desktop Integration:** Added `vault-notes.sh` launcher script (auto-detecting `pyenv`/`.venv` Python) and `--install-desktop [--autostart]` to install `~/.local/share/applications/vault-notes.desktop`, `~/.local/bin/vault-notes`, and optional KDE login autostart.
- **OS Auto-Lock & Déjà Dup Pre-Backup Hook (`lifecycle.py`):** Added D-Bus watchers for `org.freedesktop.login1.Manager.PrepareForSleep` (system suspend) and `org.freedesktop.ScreenSaver.ActiveChanged` / `org.kde.screensaver.AboutToLock` (screen lock), plus a local UNIX socket hook (`--lock-for-backup`) that runs `PRAGMA wal_checkpoint(TRUNCATE)` and locks the vault before backups.
- **Open Action Helper:** Added a 1-click **Open** button on search results that include a URL or local path (`source_ref`).
- **Opt-In KDE Notifications (`notifications.py`, `contrib/`):** Added `--notify-due` and `systemd --user` service/timer templates (`contrib/vault-notes-notify.{service,timer}`) to summarize overdue and due-today tasks.

### Fixed
- **Manual Lock Persistence:** Fixed a bug where clicking **Lock Vault**, closing the window to the tray, and clicking the tray icon silently re-unlocked the vault from the OS keyring. Manually locked vaults now stay locked until **Unlock Vault** is explicitly clicked.

---

## [1.0.0] - 2026-12-24

### Added
- Initial release of **vault-notes** under the **BSD-3-Clause** license.
- Single-file AES-256 **SQLCipher** storage (`db.py`) with WAL journaling, `PRAGMA wal_checkpoint(TRUNCATE)` on lock/quit, Porter-stemmed FTS5, and float32 embedding persistence.
- Live debounced date extraction (`parser.py`) with URL/path/IPv4 sanitization, confidence scoring (`0.0–1.0`), manual override controls, and the `due_date <=> task` invariant.
- 2-way query router (`search.py`): deterministic SQL for schedule/task queries and hybrid FTS5 BM25 + lazy-loaded/idle-unloaded ONNX (`BAAI/bge-small-en-v1.5`) RRF search with `Copy` and interactive task checkboxes.
- OS keyring integration (`keyring_auth.py`) via `org.freedesktop.secrets` (Seahorse / KDE Wallet) with native Qt passphrase dialog fallback.
- Modular `PySide6` desktop UI (`ui/`) and KDE Plasma system tray controller.
