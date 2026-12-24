<!--
SPDX-License-Identifier: BSD-3-Clause
Copyright (c) 2026 Gaurav Mishra and Gemini 4 family.
-->

# vault-notes — Data Models & Schema Reference

This document is the authoritative reference for all persistent SQLCipher database tables, FTS5 indexes, dense vector blobs, OS keyring attributes, and in-memory Python domain dataclasses in `vault-notes/`.

Future agents modifying storage, parsing, search, or UI models should consult the **Source Map** and **Agent Update Playbook** below before making changes.

---

## 1. Source Map (Where Models Live)

| Layer | File (relative to `vault-notes/`) | Key Symbols / Definitions |
| --- | --- | --- |
| **SQLCipher Schema & CRUD** | [`../db.py`](../db.py) | `_SCHEMA_SQL`, `_SELECT_ENTRY_BASE`, `EntryRecord`, `TaskQueryMode`, `VaultDB`, `VaultUnlockError`, `VaultLockedError` |
| **Parser & Classification Types** | [`../parser.py`](../parser.py) | `EntryType`, `NonTaskEntryType`, `ParseResult`, `classify_non_task()`, `parse_entry()` |
| **Search & Query Router Models** | [`../search.py`](../search.py) | `HitSource`, `RouteKind`, `SearchHit`, `SearchResponse`, `SearchEngine.MODEL_NAME` |
| **OS Keyring Secret Schema** | [`../keyring_auth.py`](../keyring_auth.py) | `SECRET_LABEL`, `SECRET_ATTRIBUTES`, `LEGACY_SECRET_ATTRIBUTES` (`org.freedesktop.secrets`) |
| **UI Model Consumers** | [`../ui/helpers.py`](../ui/helpers.py), [`../ui/capture_panel.py`](../ui/capture_panel.py), [`../ui/search_panel.py`](../ui/search_panel.py), [`../ui/lists_panel.py`](../ui/lists_panel.py) | `extract_hit_fields()`, `CapturePanel._run_live_parse()`, `CapturePanel._save_capture()`, `SearchPanel._render_hits()`, `ListsPanel._build_task_row()`, `ListsPanel._build_note_row()` |

---

## 2. Persistent SQLCipher Schema (`db.py`)

- **Database file:** `vault-notes/data/vault.db` (override via `VaultDB(db_path=...)` or `main.py --db-path`).
- **Encryption & Pragmas** (applied in `VaultDB.unlock()` in `db.py`):
  - `PRAGMA key = '<escaped-passphrase>';` (AES-256 via `sqlcipher3`)
  - `PRAGMA foreign_keys = ON;`
  - `PRAGMA journal_mode = WAL;`
  - `PRAGMA synchronous = NORMAL;`
  - On `VaultDB.lock()`: `PRAGMA wal_checkpoint(TRUNCATE);` flushes WAL frames into `vault.db` before closing.

### 2.1 `entries` Table (Primary Entity)
Defined in `_SCHEMA_SQL` (`db.py`). Stores every captured note, link, file path reference, or task.

| Column | SQLite Type | Constraints | Description |
| --- | --- | --- | --- |
| `id` | `INTEGER` | `PRIMARY KEY AUTOINCREMENT` | Stable row ID (also used as `entries_fts.rowid`). |
| `body_text` | `TEXT` | `NOT NULL` | Verbatim user-entered text (never rewritten or summarized). |
| `entry_type` | `TEXT` | `NOT NULL CHECK (entry_type IN ('note', 'link', 'file_ref', 'task'))` | Classification governed by the `due_date <=> task` invariant. |
| `source_ref` | `TEXT` | Nullable | First extracted HTTP(S) URL or local file path from `body_text` (populated even when `entry_type = 'task'`). |
| `created_at` | `TEXT` | `NOT NULL` | UTC ISO-8601 timestamp (`YYYY-MM-DDTHH:MM:SS+00:00`). |
| `updated_at` | `TEXT` | `NOT NULL` | UTC ISO-8601 timestamp updated on edits/status changes. |

### 2.2 `tasks` Table (1-to-1 Extension of `entries`)
Defined in `_SCHEMA_SQL` (`db.py`). Exists **if and only if** `entries.entry_type = 'task'`.

| Column | SQLite Type | Constraints | Description |
| --- | --- | --- | --- |
| `entry_id` | `INTEGER` | `PRIMARY KEY REFERENCES entries(id) ON DELETE CASCADE` | 1:1 foreign key to `entries.id`. |
| `due_date` | `TEXT` | `NOT NULL` | Target calendar date in strict ISO `YYYY-MM-DD` format (lexicographically sortable in SQL). |
| `date_confidence` | `REAL` | `NOT NULL DEFAULT 1.0` | Parser confidence (`0.0`–`1.0`) recorded at save time; low-confidence warnings (`< 0.75`) are shown only live during data entry before saving. |
| `status` | `TEXT` | `NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'done'))` | Task completion state. |
| `completed_at` | `TEXT` | Nullable | UTC ISO-8601 timestamp when marked `done`, or `NULL` when `open`. |

- **Index:** `idx_tasks_status_due_date ON tasks(status, due_date)` — backs `VaultDB.list_open_tasks()` and `VaultDB.query_tasks_sql()`.

### 2.3 `entries_fts` Virtual Table & Triggers (Lexical Search)
Defined in `_SCHEMA_SQL` (`db.py`). External-content SQLite **FTS5** index over `entries`.

```sql
CREATE VIRTUAL TABLE IF NOT EXISTS entries_fts USING fts5(
    body_text,
    source_ref,
    content='entries',
    content_rowid='id',
    tokenize='porter unicode61'
);
```

- **Sync Triggers (`db.py`):**
  - `entries_ai` (`AFTER INSERT ON entries`) — inserts `(new.id, new.body_text, new.source_ref)`.
  - `entries_ad` (`AFTER DELETE ON entries`) — issues FTS5 `'delete'` command for `(old.id, old.body_text, old.source_ref)`.
  - `entries_au` (`AFTER UPDATE OF body_text, source_ref ON entries`) — deletes `old` tokens and inserts `new` tokens.
- **Scoring:** `VaultDB.search_fts()` orders by `bm25(entries_fts) ASC` (more negative = stronger match in SQLite FTS5) and converts it to a positive score `max(-bm25_val, 1e-6)`.

### 2.4 `embeddings` Table (Dense Semantic Vectors)
Defined in `_SCHEMA_SQL` (`db.py`). Stores 1-to-1 dense embeddings inside the same SQLCipher file.

| Column | SQLite Type | Constraints | Description |
| --- | --- | --- | --- |
| `entry_id` | `INTEGER` | `PRIMARY KEY REFERENCES entries(id) ON DELETE CASCADE` | 1:1 foreign key to `entries.id`. |
| `vector` | `BLOB` | `NOT NULL` | Little-endian `np.float32` L2-normalized 1-D vector (`arr.astype(np.float32).tobytes()`, 384 dims = 1,536 bytes for `BAAI/bge-small-en-v1.5`). |
| `model_name` | `TEXT` | `NOT NULL` | Embedding model identifier (e.g., `"BAAI/bge-small-en-v1.5"`). |
| `updated_at` | `TEXT` | `NOT NULL` | UTC ISO-8601 timestamp when embedded. |

---

## 3. Python Domain Dataclasses & Type Aliases

### 3.1 `parser.py`
```python
EntryType = Literal["note", "link", "file_ref", "task"]
NonTaskEntryType = Literal["note", "link", "file_ref"]

@dataclass(frozen=True)
class ParseResult:
    due_date: date | None       # Extracted target date, or None
    date_confidence: float      # 0.0..1.0 (0.0 when due_date is None)
    matched_span: str | None    # Raw substring that matched the date rule
    entry_type: EntryType       # 'task' iff due_date is not None; else NonTaskEntryType
    source_ref: str | None      # First extracted HTTP(S) URL or local path, if any
```

### 3.2 `db.py`
```python
TaskQueryMode = Literal[
    "today_or_overdue",  # status = 'open' AND due_date <= ref_date
    "today_only",        # status = 'open' AND due_date = ref_date
    "overdue_only",      # status = 'open' AND due_date < ref_date
    "upcoming",          # status = 'open' AND due_date > ref_date
    "all_open",          # status = 'open'
    "on_or_before",      # status = 'open' AND due_date <= target_date
]

@dataclass
class EntryRecord:
    id: int
    body_text: str
    entry_type: str                     # 'note' | 'link' | 'file_ref' | 'task'
    source_ref: str | None
    created_at: str
    updated_at: str
    due_date: str | None = None         # Joined from tasks.due_date ('YYYY-MM-DD')
    date_confidence: float | None = None
    status: str | None = None           # Joined from tasks.status ('open' | 'done')
    completed_at: str | None = None     # Joined from tasks.completed_at
```
`EntryRecord` is hydrated exclusively by `VaultDB._row_to_entry()` from queries built on `_SELECT_ENTRY_BASE` (`entries LEFT JOIN tasks`).

### 3.3 `search.py`
```python
HitSource = Literal["sql_task", "hybrid", "fts_only"]
RouteKind = Literal["sql_task", "hybrid", "slm_stub"]

@dataclass
class SearchHit:
    entry: EntryRecord
    score: float        # Normalized 0.0..1.0 match score (RRF normalized by rank-1 max for hybrid/fts_only)
    source: HitSource

@dataclass
class SearchResponse:
    query: str
    route: RouteKind
    route_reason: str
    hits: list[SearchHit]
```

### 3.4 `keyring_auth.py` (D-Bus Secret Service Schema)
Stored in the user's default `org.freedesktop.secrets` collection (GNOME Keyring / Seahorse or KDE Wallet):
- **Item Label (`SECRET_LABEL`):** `"Vault Notes SQLCipher Vault"`
- **Lookup Attributes (`SECRET_ATTRIBUTES`):** `{"application": "vault-notes", "purpose": "sqlcipher-passphrase"}`
- **Legacy Fallback (`LEGACY_SECRET_ATTRIBUTES`):** `{"application": "notes-app", "purpose": "sqlcipher-passphrase"}` (checked on read/clear for backward compatibility).
- **Secret Payload:** UTF-8 encoded SQLCipher passphrase bytes.

---

## 4. Core Data Invariants (Must Be Preserved)

1. **`due_date <=> task` Bidirectional Invariant:**
   - `entries.entry_type == 'task'` **iff** a matching row exists in `tasks` with a non-null `due_date` (`YYYY-MM-DD`).
   - Enforced in `parser.parse_entry()`, `VaultDB.add_entry()`, `VaultDB.update_entry_due_date()`, and `CapturePanel` date override controls (`ui/capture_panel.py`).
2. **`source_ref` Preservation Across Type Transitions:**
   - A dated task containing a URL or local path still populates `entries.source_ref` via `classify_non_task(body_text)`. If its `due_date` is later cleared via `update_entry_due_date(id, None)`, `entry_type` cleanly reverts to `'link'` or `'file_ref'`.
3. **Normalized Float32 Embeddings:**
   - Vectors in `embeddings.vector` must be L2-normalized `np.float32` arrays so dot product (`mat @ q_vec` in `SearchEngine.search()`) equals cosine similarity.
   - `SearchEngine.search()` checks `len(blob) == q_vec.nbytes` to skip stale vector dimensions safely.

---

## 5. Agent Update Playbook (How to Evolve Models Safely)

### Scenario A — Adding a Column to `entries` or `tasks`
1. **Schema & Migration (`db.py`):**
   - Update `_SCHEMA_SQL` for fresh databases.
   - Because `CREATE TABLE IF NOT EXISTS` will not alter existing `data/vault.db` files, add an idempotent migration helper in `VaultDB.unlock()` right after `conn.executescript(_SCHEMA_SQL)` (inspect `PRAGMA table_info(entries)` / `PRAGMA table_info(tasks)` and run `ALTER TABLE ... ADD COLUMN ...` if missing, or track schema version via `PRAGMA user_version`).
2. **Projection & Hydration (`db.py`):**
   - Add the column to `_SELECT_ENTRY_BASE`, `VaultDB.search_fts()`'s `SELECT` list, `EntryRecord`, and `VaultDB._row_to_entry()`.
   - Update `add_entry()` / `update_entry_*()` write queries.
3. **FTS5 Index (if the new column is searchable text):**
   - Because `entries_fts` is an external-content FTS5 table, altering its columns requires dropping `entries_fts` + its 3 triggers (`entries_ai`, `entries_ad`, `entries_au`), recreating them, and running `INSERT INTO entries_fts(entries_fts) VALUES ('rebuild');`.
4. **UI (`ui/`):**
   - Update `CapturePanel._save_capture()` (`ui/capture_panel.py`), `ListsPanel._build_task_row()` / `_build_note_row()` (`ui/lists_panel.py`), and `extract_hit_fields()` (`ui/helpers.py`) / `SearchPanel._render_hits()` (`ui/search_panel.py`) if the field is user-visible.

### Scenario B — Adding a New `entry_type`
1. Update `EntryType` / `NonTaskEntryType` and `classify_non_task()` in `parser.py`.
2. Update the `CHECK (entry_type IN (...))` constraint in `db.py` (note: SQLite requires table rebuild to change a `CHECK` constraint on an existing `vault.db`).
3. Update badge/tag formatting in `ui/capture_panel.py`, `ui/lists_panel.py`, and `ui/search_panel.py`.

### Scenario C — Changing the Embedding Model (`SearchEngine.MODEL_NAME`)
1. Update `SearchEngine.MODEL_NAME` in `search.py` and the prefetch snippet in `README.md`.
2. **No manual SQL migration is required:** `VaultDB.get_entries_missing_embeddings(model_name)` automatically selects rows `WHERE emb.entry_id IS NULL OR emb.model_name != ?`, so `SearchEngine.backfill_missing_embeddings()` will re-embed existing entries transparently on the next hybrid search.

### Scenario D — Changing Keyring Lookup Attributes
1. Update `SECRET_ATTRIBUTES` in `keyring_auth.py`. If migrating existing users, check the legacy attribute dict in `get_saved_passphrase()` before falling back to `None`.
