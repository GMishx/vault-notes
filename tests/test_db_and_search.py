# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 Gaurav Mishra and Gemini 4 family.

"""Integration tests for SQLCipher VaultDB and 2-way SearchEngine routing."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from db import VaultDB, VaultLockedError, VaultUnlockError


def test_sqlcipher_wrong_key_and_locked_guards(tmp_path: Path) -> None:
    db_file = tmp_path / "vault.db"
    db = VaultDB(db_file)

    with pytest.raises(VaultLockedError):
        db.list_open_tasks()

    db.unlock("correct-secret")
    db.add_entry("Secret note")
    db.lock()

    with pytest.raises(VaultUnlockError):
        db.unlock("wrong-secret")

    db.unlock("correct-secret")
    assert len(db.list_recent_entries()) == 1
    db.lock()


def test_due_date_task_invariant_and_fts_sync(vault_db: VaultDB) -> None:
    rec = vault_db.add_entry(
        "Check portal https://example.org/runbook",
        due_date="2027-01-10",
        date_confidence=0.95,
    )
    assert rec.entry_type == "task"
    assert rec.source_ref == "https://example.org/runbook"

    reverted = vault_db.update_entry_due_date(rec.id, None)
    assert reverted.entry_type == "link"
    assert reverted.due_date is None
    assert vault_db.list_open_tasks() == []

    promoted = vault_db.update_entry_due_date(rec.id, "2027-01-11", 1.0)
    assert promoted.entry_type == "task"
    assert len(vault_db.list_open_tasks()) == 1

    vault_db.delete_entry(rec.id)
    assert vault_db.list_open_tasks() == []
    assert vault_db.search_fts("runbook") == []


def test_update_entry_and_reopen_completed_task(search_engine, vault_db: VaultDB) -> None:
    rec = search_engine.ingest_entry("Draft report", due_date="2027-03-01", date_confidence=0.95)
    assert rec.entry_type == "task"

    # Inline edit text + clear date -> converts to note and updates FTS5
    edited = search_engine.update_entry(rec.id, "Draft report notes https://example.org/final", due_date=None)
    assert edited.entry_type == "link"
    assert edited.due_date is None
    assert vault_db.list_open_tasks() == []
    assert vault_db.search_fts("final") != []

    # Promote back to task, complete it, then reopen it
    promoted = search_engine.update_entry(rec.id, "Submit final report", due_date="2027-03-05", date_confidence=1.0)
    assert promoted.entry_type == "task"
    vault_db.set_task_status(rec.id, True)
    assert vault_db.list_open_tasks() == []
    assert len(vault_db.list_completed_tasks()) == 1
    assert search_engine.search("Submit final report").hits == []

    vault_db.set_task_status(rec.id, False)
    assert len(vault_db.list_open_tasks()) == 1
    assert vault_db.list_completed_tasks() == []
    assert len(search_engine.search("Submit final report").hits) == 1


def test_reference_queries_sql_task_and_hybrid_rrf(search_engine) -> None:
    portal_text = (
        "IP Reservation requests on portal: "
        "https://portal.example.com/item?id=sc_cat_item&sys_id=42f639e"
    )
    followup_text = "Send a followup email to John for IP reserve request on 4th Jan 2027."

    search_engine.ingest_entry(portal_text, due_date=None)
    search_engine.ingest_entry(followup_text, due_date="2027-01-04", date_confidence=0.95)

    # Expected Query 1 (on due date & day after)
    for check_date in (date(2027, 1, 4), date(2027, 1, 5)):
        resp = search_engine.search("Do I have any task for today?", ref_date=check_date)
        assert resp.route == "sql_task"
        assert len(resp.hits) == 1
        assert resp.hits[0].entry.body_text == followup_text

    # Expected Query 2 (Porter-stemmed FTS5 + dense cosine RRF)
    topic_resp = search_engine.search("Reserve IP", ref_date=date(2026, 12, 24))
    assert topic_resp.route == "hybrid"
    texts = [hit.entry.body_text for hit in topic_resp.hits]
    assert portal_text in texts
    assert followup_text in texts
    assert all(0.0 < hit.score <= 1.0 for hit in topic_resp.hits)
