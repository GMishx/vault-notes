<!--
SPDX-License-Identifier: BSD-3-Clause
Copyright (c) 2026 Gaurav Mishra and Gemini 4 family.
-->

# Changelog

All notable changes to **vault-notes** are documented in this file.

---

## [4.0.0] - 2026-12-24

### Added
- **Inline Entry Editing (`ui/inline_editor.py`, `db.py`, `search.py`, `ui/lists_panel.py`, `ui/search_panel.py`):** Added an **Edit** button to rows in **Tasks**, **Notes and others**, and **Search** that swaps the row inline into `InlineEntryEditor` with live date parsing, manual due-date override/clear, `Ctrl+Enter` to save, and `Esc` to cancel. Updates persist to SQLCipher, refresh FTS5 via triggers, and recompute dense embeddings.
- **Completed Tasks & Reopening (`db.py`, `ui/lists_panel.py`):** Added `VaultDB.list_completed_tasks()` and a **Completed (N)** section at the bottom of the **Tasks** tab with checked checkboxes; unchecking any completed task reopens it immediately.

---

## [3.0.0] - 2026-12-24

### Added
- **PEP 621 Packaging & Dedicated Installer (`pyproject.toml`, `installer.py`):** Migrated to `pyproject.toml` (`[dev]` and `[slm]` extras, `tests` package included, and `[project.scripts]` entrypoints `vault-notes` and `vault-notes-install`). Moved embedding warmup (`BAAI/bge-small-en-v1.5`), GPU-aware `llama-cpp-python` + GGUF setup, and KDE `.desktop`/autostart installation into `vault-notes-install` (`installer.py`), keeping `main.py` purely for app runtime.
- **Smart GPU Offload (`installer.py`, `slm.py`):** `vault-notes-install` detects NVIDIA CUDA (`nvidia-smi`), builds `llama-cpp-python` natively with `-DGGML_CUDA=on -DGGML_NATIVE=on` when `nvcc` + `cmake` are present (avoiding AVX-512 mismatches on prebuilt wheels) or falls back across prebuilt `cu132`–`cu118` / `cpu` wheels. `LocalSLM` automatically sets `n_gpu_layers=-1` (overridable via `VAULT_NOTES_SLM_GPU_LAYERS`, with automatic CPU fallback) while still unloading VRAM/RAM when idle or locked.
- **Automated Test Suite (`tests/`):** Added unit tests for `parser.py`, SQLCipher + FTS5/RRF integration tests for `db.py` & `search.py`, headless Qt widget tests (`QT_QPA_PLATFORM=offscreen`) for `ui/`, and v3 feature tests for export, `mailto:`, GPU detection, and SLM Route 3 (including automatic low-confidence fallback).
- **On-Demand Local Quantized SLM (`slm.py`, `search.py`, `ui/search_panel.py`):** Replaced `_route_slm_stub()` with Route 3 (`LocalSLM` via `llama-cpp-python` + `.gguf` in `data/models/`), added automatic Route 3 fallback when hybrid search confidence is below `0.45` (or when no hybrid hits match), and added **live streaming SLM responses** via a non-blocking `QThread` worker (`stream=True`).
- **Export Utilities (`export.py`, `db.py`, `ui/main_window.py`):** Added `VaultDB.checkpoint()` and an **Export** dialog supporting plaintext Markdown (`.md`, with confirmation prompt) and checkpointed encrypted SQLCipher backup copies (`.db`).
- **Quick Email Draft (`mailto:`):** Added `extract_mailto_uri()` and an **Email** button on follow-up/email task hits in `SearchPanel`.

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
