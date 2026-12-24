<!--
SPDX-License-Identifier: BSD-3-Clause
Copyright (c) 2026 Gaurav Mishra and Gemini 4 family.
-->

# vault-notes — v2 & v3 Roadmap / Future Ideas

---

## v2 Scope (In Progress)
1. **STDOUT Logging & Version Status Bar:** Console-only `logging` (`sys.stdout`, no log files) and bottom-right version + 5-char git SHA badge.
2. **Dedicated Workspace Panes:** Separate **Capture & Search**, **Tasks**, and **Notes and others** into distinct top-level views so long task lists stay uncluttered.
3. **Easy App Startup:** One-command launcher script + KDE `.desktop` launcher / Autostart template.
4. **OS Sleep / Screen-Lock Auto-Lock & Déjà Dup Pre-Backup Hook**
5. **Action Helpers & Richer Export** (`xdg-open`, `mailto:`, Markdown/encrypted export)
6. **KDE Plasma Push Notifications** (`systemd --user` timer + `org.freedesktop.Notifications`)

---

## Deferred to v3

## 1. Automated Test Suite (`pytest` + `pytest-qt`)
Explicitly deferred from v1. Introduce a comprehensive automated test suite covering:
- **Unit Tests for `parser.py`:** Explicit calendar dates (`4th Jan 2027`, ISO dates, unambiguous numeric dates like `25-12-2026`), relative dates (`tomorrow`, `in 3 days`), URL hex/query-param false-positive immunity (verifying long `sys_id` / `topic_id` URLs yield `due_date = None` and `entry_type = 'link'`), confidence scoring (`0.0–1.0`), and the `due_date != None <=> entry_type == 'task'` invariant.
- **Encrypted DB & Hybrid Search Integration Tests (`db.py` + `search.py`):** End-to-end tests against a temporary SQLCipher vault verifying wrong-key rejection, `PRAGMA wal_checkpoint(TRUNCATE)` behavior, FTS5 trigger synchronization, and the IT portal link + John follow-up reference queries (`"Do I have any task for today?"` -> `sql_task` and `"Reserve IP"` -> `hybrid` RRF).
- **Headless Qt Widget Tests (`ui/` + `main.py`):** `pytest-qt` tests running under `QT_QPA_PLATFORM=offscreen` covering live debounced date badge updates, manual date clearing/override, checklist completion toggles, and Lock/Unlock state transitions.

---

## 2. On-Demand Local Quantized SLM Fallback / Synthesis (Route 3)
Extend `search.py` with an optional third route powered by a small quantized GGUF instruct model via `llama-cpp-python` (e.g., `Qwen2.5-1.5B-Instruct` or `Qwen2.5-3B-Instruct` Q4_K_M stored under `data/models/`):
- **Strictly On-Demand Lifecycle:** Loaded into RAM only when the user explicitly requests natural-language answer synthesis or complex multi-entry reasoning, and unloaded automatically after an idle timeout or vault lock.
- **Strict Grounding & Verbatim Pinning:** Prompted exclusively with top-K retrieved entry IDs; all URLs and filesystem paths remain rendered directly from the underlying SQLite rows beneath the answer so the model can never corrupt or hallucinate links.

---

## 3. KDE Plasma Push Notifications
Add opt-in desktop reminders while preserving the zero-daemon idle footprint when disabled:
- Lightweight `systemd --user` timer (e.g., morning digest at 09:00 and afternoon check) or Qt D-Bus notification (`org.freedesktop.Notifications` / `notify-send`) summarizing **Overdue** and **Today** open task counts when the vault keyring secret is unlocked.

---

## 4. Action Helpers & Richer Export
Enhance day-to-day ergonomics around stored references and portability:
- **1-Click Open Helpers:** Optional action buttons next to `link` and `file_ref` results invoking `xdg-open` (opening URLs in the default browser or revealing local files/directories in Dolphin).
- **Quick Email Draft (`mailto:`):** Optional helper on follow-up tasks to pre-populate a `mailto:` draft in the user's mail client.
- **Export Utilities:** Encrypted backup bundle export and explicit, user-confirmed Markdown export for selected entries or task lists.

---

## 5. OS Sleep / Screen-Lock Auto-Lock & Déjà Dup Pre-Backup Hook
Harden operational security and backup automation across desktop lifecycle events:
- **Automatic Vault Lock on Suspend / Screen Lock:** Subscribe on the session/system D-Bus to `org.freedesktop.login1.Manager.PrepareForSleep` and KDE Plasma `org.freedesktop.ScreenSaver.ActiveChanged` signals so the SQLCipher connection is checkpointed (`PRAGMA wal_checkpoint(TRUNCATE)`) and wiped from memory automatically before suspend or screen lock.
- **Déjà Dup Pre-Backup Hook:** Provide a small helper script / D-Bus command (`lock-for-backup`) that triggers an immediate WAL truncate checkpoint prior to scheduled Déjà Dup runs even if the app window was left unlocked.
