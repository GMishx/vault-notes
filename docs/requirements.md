<!--
SPDX-License-Identifier: BSD-3-Clause
Copyright (c) 2026 Gaurav Mishra and Gemini 4 family.
-->

# vault-notes — v1 Requirements

## 1. Objective & Context

A 100% offline, local-first personal memory and task desktop application for **Debian Linux (KDE Plasma)**. The application captures free-form text notes, URLs, local file path references, and dated tasks in an encrypted single-file vault, supporting natural-language recall and deterministic task tracking with a near-zero idle resource footprint.

---

## 2. Hard Constraints

### 2.1 Platform & Architecture
- **OS / Desktop Environment:** Debian Linux running KDE Plasma.
- **Single-Process Native Desktop UI:** Pure `PySide6` (Qt6) application window paired with a persistent KDE system tray icon (`QSystemTrayIcon`).
- **Zero Network Surface:** No embedded HTTP/web server, no localhost ports, and no background daemon sockets exposed.

### 2.2 Data Model & Scale
- **Text-Only Storage:** Stores UTF-8 text entries only (`note`, `link`, `file_ref`, `task`). File references store filesystem paths (e.g., `/home/...` or `~/...`), never binary blobs or attachments.
- **Expected Scale:** ~2–3 entries per week (~100–150 entries/year; <2,000 entries over a decade).

### 2.3 Deterministic Entry Type & Date Rule
- **Live Date Extraction:** As the user types, input text is debounced and scanned for natural or explicit dates, producing:
  - `due_date` (`YYYY-MM-DD` ISO date or `None`)
  - `date_confidence` (`0.0`–`1.0`)
- **UI Controls & Confidence Feedback:**
  - Detected dates populate a date badge/picker that the user can manually override or clear before saving.
  - Low-confidence detections (e.g., ambiguous relative expressions) are visually highlighted so the user can confirm or adjust the target date.
- **Hard Invariant (`due_date <=> task`):**
  - An entry has a non-null `due_date` **if and only if** `entry_type = 'task'`.
  - Undated tasks do not exist in v1.
  - Clearing `due_date` automatically reclassifies the entry as `link` (if it contains an `http://` or `https://` URL), `file_ref` (if it references a local file path), or `note` otherwise. Conversely, assigning a `due_date` promotes any entry to `entry_type = 'task'`.

### 2.4 Preemptive Task View
- **Date-Grouped Checklist:** Open tasks are displayed in a preemptive checklist grouped by date bucket:
  1. **Overdue** (`due_date < today`)
  2. **Today** (`due_date = today`)
  3. **Upcoming** (`due_date > today`, ordered chronologically)
- Users can check off **Upcoming** tasks early whenever free time is available, as well as reopen or edit existing tasks.

### 2.5 Output Modes & Verbatim Integrity (v1)
- **Text-Only Verbatim Recall:** Search and recall results display the exact stored text, timestamps, entry metadata, and extracted URLs/paths verbatim.
- **Zero Hallucination / Zero Rewriting:** Stored URLs (including long query strings and hex identifiers) and file paths are never summarized, truncated, or rewritten.

### 2.6 Notifications (v1)
- **Pull-Based Only:** No background popups, timers, or push notifications in v1. Users review tasks on demand by opening the app or clicking the KDE system tray icon.

### 2.7 Security, Encryption & Backup Safety
- **App-Level Encryption at Rest:** Single-file **SQLCipher** (AES-256) database stored at `vault-notes/data/vault.db`, layered on top of OS-level LUKS full-disk encryption.
- **OS Keyring Integration:** Vault passphrase is stored and retrieved via D-Bus Secret Service (`org.freedesktop.secrets` — GNOME Keyring / Seahorse or KDE Wallet):
  - Unlocks seamlessly via the native OS keyring prompt once per login session.
  - Falls back to a native Qt password dialog (with an optional **"Save passphrase in system keyring"** checkbox) if Secret Service is unavailable or no secret is stored yet.
- **Manual Lock / Unlock & Backup Consistency:**
  - System tray menu and main window provide explicit **Lock Vault** and **Unlock Vault** actions.
  - Locking or quitting executes `PRAGMA wal_checkpoint(TRUNCATE)` before closing the SQLCipher handle and clearing sensitive UI state from memory, ensuring `vault-notes/data/vault.db` is self-contained and safe for single-folder **Déjà Dup** backups.

### 2.8 Network & Resource Budget
- **100% Offline Runtime:** Zero outbound network calls during normal operation after a one-time local ONNX embedding model download cached under `vault-notes/data/models/`.
- **Resource Footprint:**
  - **Idle / Minimized to Tray / Locked:** Near-zero CPU and minimal RAM; the ONNX embedding model is lazy-loaded only when needed and automatically unloaded from memory after an idle timeout or upon vault lock.
  - **Active Ingest / Search Burst Ceiling:** Up to 25 GB RAM and 15 vCPUs available on the workstation if needed, though v1 ONNX + SQLCipher operations use well under 500 MB RAM.

---

## 3. Reference Inputs & Expected v1 Queries

### Reference Entries
1. **Sample 1 (Link):**
   ```text
   Raising IP reservation request from IT portal: https://portal.example.com/item?id=sc_cat_item&sys_id=42f639e&topic_id=0e8b
   ```
   - Stored as `entry_type = 'link'`, `due_date = NULL` (hex IDs in query parameters must **not** trigger false-positive date extraction).

2. **Sample 2 (Dated Task):**
   ```text
   Send a followup email to John for IP reserve request on 4th Jan 2027.
   ```
   - Live date parser extracts `due_date = '2027-01-04'` with high confidence; stored as `entry_type = 'task'`, `status = 'open'`.

### Expected v1 Query Behavior
1. **Expected Query 1 (executed on `2027-01-04` or `2027-01-05`):**
   - **Input:** `Do I have any task for today?`
   - **Routing:** Deterministic task SQL route (`status = 'open' AND due_date <= :today`).
   - **Result:** Returns the open John follow-up task (`due_date = 2027-01-04`, surfaced as **Today** on 4 Jan 2027 or **Overdue** on 5 Jan 2027).

2. **Expected Query 2:**
   - **Input:** `Reserve IP`
   - **Routing:** Hybrid search route combining SQLite FTS5 BM25 (`porter unicode61` stemming matches `reserve` <-> `reservation`) and dense ONNX semantic embeddings (`BAAI/bge-small-en-v1.5`) via Reciprocal Rank Fusion (RRF).
   - **Result:** Retrieves **Sample 1** with the exact, unmodified portal URL alongside **Sample 2** (the related John follow-up task) for complete context.
