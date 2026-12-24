<!--
SPDX-License-Identifier: BSD-3-Clause
Copyright (c) 2026 Gaurav Mishra and Gemini 4 family.
-->

# vault-notes — v3 Roadmap & Future Ideas

The capabilities below are deferred to **v3** (v2.0.0 shipped dedicated workspace panes, `STDOUT` logging, bottom-right version+SHA status bar, `vault-notes.sh` + `--install-desktop`, D-Bus suspend/screen-lock auto-lock, `--lock-for-backup`, `Open` on search hits, and `--notify-due` KDE notifications).

---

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

## 3. Additional Action Helpers & Richer Export
Enhance day-to-day ergonomics around stored references and portability (building on the `Open` button shipped in v2.0.0):
- **Quick Email Draft (`mailto:`):** Optional helper on follow-up tasks to pre-populate a `mailto:` draft in the user's mail client.
- **Export Utilities:** Encrypted backup bundle export and explicit, user-confirmed Markdown export for selected entries or task lists.
