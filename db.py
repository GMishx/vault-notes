# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 Gaurav Mishra and Gemini 4 family.

"""Encrypted SQLCipher storage layer for the vault-notes encrypted vault.

Provides thread-safe CRUD, deterministic SQL task queries, Porter-stemmed FTS5
lexical search, and float32 vector blob persistence inside a single encrypted
SQLite/SQLCipher database file.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
import os
from pathlib import Path
import threading
from typing import Literal

from sqlcipher3 import dbapi2 as sqlcipher

if __package__:
    from .parser import classify_non_task
else:
    from parser import classify_non_task

TaskQueryMode = Literal[
    "today_or_overdue",
    "today_only",
    "overdue_only",
    "upcoming",
    "all_open",
    "on_or_before",
]

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    body_text TEXT NOT NULL,
    entry_type TEXT NOT NULL CHECK (entry_type IN ('note', 'link', 'file_ref', 'task')),
    source_ref TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tasks (
    entry_id INTEGER PRIMARY KEY REFERENCES entries(id) ON DELETE CASCADE,
    due_date TEXT NOT NULL,
    date_confidence REAL NOT NULL DEFAULT 1.0,
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'done')),
    completed_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_tasks_status_due_date ON tasks(status, due_date);

CREATE VIRTUAL TABLE IF NOT EXISTS entries_fts USING fts5(
    body_text,
    source_ref,
    content='entries',
    content_rowid='id',
    tokenize='porter unicode61'
);

CREATE TRIGGER IF NOT EXISTS entries_ai AFTER INSERT ON entries BEGIN
    INSERT INTO entries_fts(rowid, body_text, source_ref)
    VALUES (new.id, new.body_text, new.source_ref);
END;

CREATE TRIGGER IF NOT EXISTS entries_ad AFTER DELETE ON entries BEGIN
    INSERT INTO entries_fts(entries_fts, rowid, body_text, source_ref)
    VALUES ('delete', old.id, old.body_text, old.source_ref);
END;

CREATE TRIGGER IF NOT EXISTS entries_au AFTER UPDATE OF body_text, source_ref ON entries BEGIN
    INSERT INTO entries_fts(entries_fts, rowid, body_text, source_ref)
    VALUES ('delete', old.id, old.body_text, old.source_ref);
    INSERT INTO entries_fts(rowid, body_text, source_ref)
    VALUES (new.id, new.body_text, new.source_ref);
END;

CREATE TABLE IF NOT EXISTS embeddings (
    entry_id INTEGER PRIMARY KEY REFERENCES entries(id) ON DELETE CASCADE,
    vector BLOB NOT NULL,
    model_name TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""

_SELECT_ENTRY_BASE = """
SELECT
    e.id,
    e.body_text,
    e.entry_type,
    e.source_ref,
    e.created_at,
    e.updated_at,
    t.due_date,
    t.date_confidence,
    t.status,
    t.completed_at
FROM entries e
LEFT JOIN tasks t ON t.entry_id = e.id
"""


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _normalize_iso_date(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    if not stripped:
        return None
    return date.fromisoformat(stripped).isoformat()


@dataclass
class EntryRecord:
    id: int
    body_text: str
    entry_type: str               # 'note' | 'link' | 'file_ref' | 'task'
    source_ref: str | None
    created_at: str
    updated_at: str
    due_date: str | None = None   # ISO 'YYYY-MM-DD' if task
    date_confidence: float | None = None
    status: str | None = None     # 'open' | 'done' if task
    completed_at: str | None = None


class VaultUnlockError(Exception):
    """Raised when the SQLCipher passphrase is invalid or DB cannot be unlocked."""


class VaultLockedError(Exception):
    """Raised when a DB operation is attempted while locked."""


class VaultDB:
    def __init__(self, db_path: Path | str | None = None) -> None:
        default_path = Path(__file__).resolve().parent / "data" / "vault.db"
        self._db_path: Path = Path(db_path) if db_path is not None else default_path
        self._conn: sqlcipher.Connection | None = None
        self._lock = threading.RLock()

    @property
    def db_path(self) -> Path:
        return self._db_path

    def exists(self) -> bool:
        return self._db_path.is_file() and self._db_path.stat().st_size > 0

    @property
    def is_unlocked(self) -> bool:
        with self._lock:
            return self._conn is not None

    def unlock(self, passphrase: str) -> None:
        if not passphrase:
            raise VaultUnlockError("Passphrase cannot be empty.")

        with self._lock:
            if self._conn is not None:
                self.lock()

            data_dir = self._db_path.parent
            dir_created = not data_dir.exists()
            data_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
            if dir_created:
                try:
                    os.chmod(data_dir, 0o700)
                except OSError:
                    pass

            try:
                conn = sqlcipher.connect(str(self._db_path), check_same_thread=False)
            except sqlcipher.Error as exc:
                raise VaultUnlockError(f"Failed to open vault database: {exc}") from exc

            conn.row_factory = sqlcipher.Row
            escaped = passphrase.replace("'", "''")
            try:
                conn.execute(f"PRAGMA key = '{escaped}';")
                conn.execute("SELECT count(*) FROM sqlite_master;").fetchone()
            except sqlcipher.DatabaseError as exc:
                try:
                    conn.close()
                except Exception:
                    pass
                raise VaultUnlockError(
                    "Incorrect passphrase or corrupted database."
                ) from exc

            try:
                conn.execute("PRAGMA foreign_keys = ON;")
                conn.execute("PRAGMA journal_mode = WAL;")
                conn.execute("PRAGMA synchronous = NORMAL;")
                conn.executescript(_SCHEMA_SQL)
                # Ensure foreign_keys remains ON after executescript()
                conn.execute("PRAGMA foreign_keys = ON;")
                conn.commit()
            except sqlcipher.Error as exc:
                try:
                    conn.close()
                except Exception:
                    pass
                raise VaultUnlockError(
                    f"Failed to initialize vault schema: {exc}"
                ) from exc

            try:
                os.chmod(self._db_path, 0o600)
            except OSError:
                pass

            self._conn = conn

    def checkpoint(self) -> None:
        """Flush WAL frames into the main encrypted SQLCipher file."""
        with self._lock:
            conn = self._require_conn()
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")

    def lock(self) -> None:
        with self._lock:
            if self._conn is None:
                return
            conn = self._conn
            self._conn = None
            try:
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
            except Exception:
                pass
            try:
                conn.close()
            except Exception:
                pass

    def _require_conn(self) -> sqlcipher.Connection:
        if self._conn is None:
            raise VaultLockedError("Vault is locked. Unlock before accessing data.")
        return self._conn

    @staticmethod
    def _row_to_entry(row: sqlcipher.Row) -> EntryRecord:
        return EntryRecord(
            id=int(row["id"]),
            body_text=str(row["body_text"]),
            entry_type=str(row["entry_type"]),
            source_ref=row["source_ref"],
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
            due_date=row["due_date"],
            date_confidence=(
                float(row["date_confidence"])
                if row["date_confidence"] is not None
                else None
            ),
            status=row["status"],
            completed_at=row["completed_at"],
        )

    def _get_entry_unlocked(self, conn: sqlcipher.Connection, entry_id: int) -> EntryRecord:
        row = conn.execute(
            f"{_SELECT_ENTRY_BASE} WHERE e.id = ?",
            (entry_id,),
        ).fetchone()
        if row is None:
            raise KeyError(f"Entry {entry_id} does not exist.")
        return self._row_to_entry(row)

    def add_entry(
        self,
        body_text: str,
        due_date: str | None = None,
        date_confidence: float = 1.0,
        embedding: bytes | None = None,
        embedding_model: str | None = None,
    ) -> EntryRecord:
        if not body_text or not body_text.strip():
            raise ValueError("Entry body_text cannot be empty.")

        due_iso = _normalize_iso_date(due_date)
        non_task_type, source_ref = classify_non_task(body_text)
        entry_type = "task" if due_iso is not None else non_task_type
        now = _utc_now_iso()

        with self._lock:
            conn = self._require_conn()
            with conn:
                cur = conn.execute(
                    """
                    INSERT INTO entries (body_text, entry_type, source_ref, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (body_text, entry_type, source_ref, now, now),
                )
                entry_id = int(cur.lastrowid)

                if due_iso is not None:
                    conn.execute(
                        """
                        INSERT INTO tasks (entry_id, due_date, date_confidence, status, completed_at)
                        VALUES (?, ?, ?, 'open', NULL)
                        """,
                        (entry_id, due_iso, float(date_confidence)),
                    )

                if embedding is not None and embedding_model is not None:
                    conn.execute(
                        """
                        INSERT INTO embeddings (entry_id, vector, model_name, updated_at)
                        VALUES (?, ?, ?, ?)
                        """,
                        (entry_id, embedding, embedding_model, now),
                    )

            return self._get_entry_unlocked(conn, entry_id)

    def set_task_status(self, entry_id: int, done: bool) -> None:
        status = "done" if done else "open"
        now = _utc_now_iso()
        completed_at = now if done else None

        with self._lock:
            conn = self._require_conn()
            with conn:
                conn.execute(
                    """
                    UPDATE tasks
                    SET status = ?, completed_at = ?
                    WHERE entry_id = ?
                    """,
                    (status, completed_at, entry_id),
                )
                conn.execute(
                    "UPDATE entries SET updated_at = ? WHERE id = ?",
                    (now, entry_id),
                )

    def update_entry_due_date(
        self,
        entry_id: int,
        due_date: str | None,
        date_confidence: float = 1.0,
    ) -> EntryRecord:
        due_iso = _normalize_iso_date(due_date)
        now = _utc_now_iso()

        with self._lock:
            conn = self._require_conn()
            existing = self._get_entry_unlocked(conn, entry_id)
            non_task_type, source_ref = classify_non_task(existing.body_text)

            with conn:
                if due_iso is not None:
                    conn.execute(
                        """
                        UPDATE entries
                        SET entry_type = 'task', source_ref = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (source_ref, now, entry_id),
                    )
                    conn.execute(
                        """
                        INSERT INTO tasks (entry_id, due_date, date_confidence, status, completed_at)
                        VALUES (?, ?, ?, 'open', NULL)
                        ON CONFLICT(entry_id) DO UPDATE SET
                            due_date = excluded.due_date,
                            date_confidence = excluded.date_confidence
                        """,
                        (entry_id, due_iso, float(date_confidence)),
                    )
                else:
                    conn.execute(
                        """
                        UPDATE entries
                        SET entry_type = ?, source_ref = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (non_task_type, source_ref, now, entry_id),
                    )
                    conn.execute("DELETE FROM tasks WHERE entry_id = ?", (entry_id,))

            return self._get_entry_unlocked(conn, entry_id)

    def update_entry(
        self,
        entry_id: int,
        body_text: str,
        due_date: str | None = None,
        date_confidence: float = 1.0,
    ) -> EntryRecord:
        """Update an entry's verbatim text and due_date while preserving invariants."""
        if not body_text or not body_text.strip():
            raise ValueError("Entry body_text cannot be empty.")

        due_iso = _normalize_iso_date(due_date)
        non_task_type, source_ref = classify_non_task(body_text)
        entry_type = "task" if due_iso is not None else non_task_type
        now = _utc_now_iso()

        with self._lock:
            conn = self._require_conn()
            self._get_entry_unlocked(conn, entry_id)
            with conn:
                conn.execute(
                    """
                    UPDATE entries
                    SET body_text = ?, entry_type = ?, source_ref = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (body_text, entry_type, source_ref, now, entry_id),
                )
                if due_iso is not None:
                    conn.execute(
                        """
                        INSERT INTO tasks (entry_id, due_date, date_confidence, status, completed_at)
                        VALUES (?, ?, ?, 'open', NULL)
                        ON CONFLICT(entry_id) DO UPDATE SET
                            due_date = excluded.due_date,
                            date_confidence = excluded.date_confidence
                        """,
                        (entry_id, due_iso, float(date_confidence)),
                    )
                else:
                    conn.execute("DELETE FROM tasks WHERE entry_id = ?", (entry_id,))

            return self._get_entry_unlocked(conn, entry_id)

    def delete_entry(self, entry_id: int) -> None:
        with self._lock:
            conn = self._require_conn()
            with conn:
                conn.execute("DELETE FROM entries WHERE id = ?", (entry_id,))

    def list_open_tasks(self) -> list[EntryRecord]:
        with self._lock:
            conn = self._require_conn()
            rows = conn.execute(
                f"""
                {_SELECT_ENTRY_BASE}
                WHERE t.status = 'open'
                ORDER BY t.due_date ASC, e.id ASC
                """
            ).fetchall()
            return [self._row_to_entry(r) for r in rows]

    def list_completed_tasks(self, limit: int = 30) -> list[EntryRecord]:
        with self._lock:
            conn = self._require_conn()
            rows = conn.execute(
                f"""
                {_SELECT_ENTRY_BASE}
                WHERE t.status = 'done'
                ORDER BY t.completed_at DESC, e.id DESC
                LIMIT ?
                """,
                (int(limit),),
            ).fetchall()
            return [self._row_to_entry(r) for r in rows]

    def list_recent_entries(
        self,
        limit: int = 30,
        include_tasks: bool = False,
    ) -> list[EntryRecord]:
        with self._lock:
            conn = self._require_conn()
            if include_tasks:
                rows = conn.execute(
                    f"""
                    {_SELECT_ENTRY_BASE}
                    ORDER BY e.created_at DESC, e.id DESC
                    LIMIT ?
                    """,
                    (int(limit),),
                ).fetchall()
            else:
                rows = conn.execute(
                    f"""
                    {_SELECT_ENTRY_BASE}
                    WHERE e.entry_type != 'task'
                    ORDER BY e.created_at DESC, e.id DESC
                    LIMIT ?
                    """,
                    (int(limit),),
                ).fetchall()
            return [self._row_to_entry(r) for r in rows]

    def query_tasks_sql(
        self,
        mode: TaskQueryMode,
        ref_date: str,
        target_date: str | None = None,
    ) -> list[EntryRecord]:
        ref_iso = date.fromisoformat(ref_date).isoformat()

        with self._lock:
            conn = self._require_conn()
            if mode == "today_or_overdue":
                sql = f"""
                    {_SELECT_ENTRY_BASE}
                    WHERE t.status = 'open' AND t.due_date <= ?
                    ORDER BY t.due_date ASC, e.id ASC
                """
                params: tuple[object, ...] = (ref_iso,)
            elif mode == "today_only":
                sql = f"""
                    {_SELECT_ENTRY_BASE}
                    WHERE t.status = 'open' AND t.due_date = ?
                    ORDER BY t.due_date ASC, e.id ASC
                """
                params = (ref_iso,)
            elif mode == "overdue_only":
                sql = f"""
                    {_SELECT_ENTRY_BASE}
                    WHERE t.status = 'open' AND t.due_date < ?
                    ORDER BY t.due_date ASC, e.id ASC
                """
                params = (ref_iso,)
            elif mode == "upcoming":
                sql = f"""
                    {_SELECT_ENTRY_BASE}
                    WHERE t.status = 'open' AND t.due_date > ?
                    ORDER BY t.due_date ASC, e.id ASC
                """
                params = (ref_iso,)
            elif mode == "all_open":
                sql = f"""
                    {_SELECT_ENTRY_BASE}
                    WHERE t.status = 'open'
                    ORDER BY t.due_date ASC, e.id ASC
                """
                params = ()
            elif mode == "on_or_before":
                cutoff_iso = (
                    date.fromisoformat(target_date).isoformat()
                    if target_date
                    else ref_iso
                )
                sql = f"""
                    {_SELECT_ENTRY_BASE}
                    WHERE t.status = 'open' AND t.due_date <= ?
                    ORDER BY t.due_date ASC, e.id ASC
                """
                params = (cutoff_iso,)
            else:
                raise ValueError(f"Unsupported task query mode: {mode!r}")

            rows = conn.execute(sql, params).fetchall()
            return [self._row_to_entry(r) for r in rows]

    def search_fts(
        self,
        fts_query: str,
        limit: int = 20,
    ) -> list[tuple[EntryRecord, float]]:
        if not fts_query or not fts_query.strip():
            return []

        with self._lock:
            conn = self._require_conn()
            try:
                rows = conn.execute(
                    """
                    SELECT
                        e.id,
                        e.body_text,
                        e.entry_type,
                        e.source_ref,
                        e.created_at,
                        e.updated_at,
                        t.due_date,
                        t.date_confidence,
                        t.status,
                        t.completed_at,
                        bm25(entries_fts) AS raw_bm25
                    FROM entries_fts
                    JOIN entries e ON e.id = entries_fts.rowid
                    LEFT JOIN tasks t ON t.entry_id = e.id
                    WHERE entries_fts MATCH ?
                    ORDER BY raw_bm25 ASC
                    LIMIT ?
                    """,
                    (fts_query, int(limit)),
                ).fetchall()
            except sqlcipher.OperationalError:
                return []

            results: list[tuple[EntryRecord, float]] = []
            for row in rows:
                bm25_val = float(row["raw_bm25"])
                positive_score = max(-bm25_val, 1e-6)
                results.append((self._row_to_entry(row), positive_score))
            return results

    def load_all_embeddings(self) -> list[tuple[int, bytes]]:
        with self._lock:
            conn = self._require_conn()
            rows = conn.execute(
                "SELECT entry_id, vector FROM embeddings ORDER BY entry_id ASC"
            ).fetchall()
            return [(int(r["entry_id"]), bytes(r["vector"])) for r in rows]

    def get_entries_by_ids(self, ids: list[int]) -> dict[int, EntryRecord]:
        if not ids:
            return {}
        unique_ids = list(dict.fromkeys(int(i) for i in ids))
        placeholders = ",".join("?" for _ in unique_ids)

        with self._lock:
            conn = self._require_conn()
            rows = conn.execute(
                f"{_SELECT_ENTRY_BASE} WHERE e.id IN ({placeholders})",
                tuple(unique_ids),
            ).fetchall()
            return {int(r["id"]): self._row_to_entry(r) for r in rows}

    def get_entries_missing_embeddings(self, model_name: str) -> list[EntryRecord]:
        with self._lock:
            conn = self._require_conn()
            rows = conn.execute(
                f"""
                {_SELECT_ENTRY_BASE}
                LEFT JOIN embeddings emb ON emb.entry_id = e.id
                WHERE emb.entry_id IS NULL OR emb.model_name != ?
                ORDER BY e.id ASC
                """,
                (model_name,),
            ).fetchall()
            return [self._row_to_entry(r) for r in rows]

    def upsert_embedding(
        self,
        entry_id: int,
        vector: bytes,
        model_name: str,
    ) -> None:
        now = _utc_now_iso()
        with self._lock:
            conn = self._require_conn()
            with conn:
                conn.execute(
                    """
                    INSERT INTO embeddings (entry_id, vector, model_name, updated_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(entry_id) DO UPDATE SET
                        vector = excluded.vector,
                        model_name = excluded.model_name,
                        updated_at = excluded.updated_at
                    """,
                    (int(entry_id), vector, model_name, now),
                )
