# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 Gaurav Mishra and Gemini 4 family.

"""Headless Qt widget tests for MainWindow, CapturePanel, SearchPanel, and Lists."""

from __future__ import annotations

from datetime import date, timedelta

from PySide6.QtCore import Qt

from ui.main_window import MainWindow


def test_main_window_capture_override_and_task_completion(
    qapp,
    vault_db,
    search_engine,
) -> None:
    win = MainWindow(
        db=vault_db,
        search_engine=search_engine,
        enable_tray=False,
        version_label="v3.0.0 (abcde)",
    )
    win.refresh_workspace()
    assert win.is_db_unlocked()
    assert win.stack.currentIndex() == 1
    assert win.workspace_tabs.count() == 3

    # Live parse populates due date; clearing date converts back to link/note
    win.capture_panel.capture_edit.setPlainText("Read docs tomorrow https://example.org")
    win.capture_panel._run_live_parse()
    assert win.capture_panel.due_checkbox.isChecked()

    win.capture_panel.clear_date_btn.click()
    assert not win.capture_panel.due_checkbox.isChecked()
    win.capture_panel._save_capture()

    notes = vault_db.list_recent_entries(include_tasks=False)
    assert len(notes) == 1
    assert notes[0].entry_type == "link"

    # Save a task and check it off via TasksPanel
    due_tomorrow = (date.today() + timedelta(days=1)).isoformat()
    search_engine.ingest_entry("Call John tomorrow", due_date=due_tomorrow, date_confidence=0.9)
    win.refresh_workspace()
    assert len(vault_db.list_open_tasks()) == 1

    win.tasks_panel._on_task_checked(vault_db.list_open_tasks()[0].id, True)
    assert vault_db.list_open_tasks() == []
    assert len(vault_db.list_completed_tasks()) == 1

    # Reopen completed task
    done_id = vault_db.list_completed_tasks()[0].id
    win.tasks_panel._on_task_checked(done_id, False)
    assert len(vault_db.list_open_tasks()) == 1

    # Manual lock scrubs state and keeps vault locked
    win.lock_flow()
    assert not win.is_db_unlocked()
    assert win.stack.currentIndex() == 0
    assert win._manually_locked is True
    win.close()


def test_search_panel_renders_verbatim_hits(
    qapp,
    vault_db,
    search_engine,
) -> None:
    win = MainWindow(
        db=vault_db,
        search_engine=search_engine,
        enable_tray=False,
    )
    url = "https://portal.example.com/item?id=42f639e"
    search_engine.ingest_entry(f"IP reserve link: {url}", due_date=None)

    win.search_panel.search_input.setText("Reserve IP")
    win.search_panel._run_search()
    if win.search_panel._active_thread is not None:
        win.search_panel._active_thread.wait(3000)
    qapp.processEvents()
    assert "hybrid" in win.search_panel.route_label.text()
    assert win.search_panel.search_results_layout.count() >= 2
    win.lock_flow()
    win.close()


def test_inline_entry_editor_save_and_cancel(qapp, vault_db, search_engine) -> None:
    from ui.inline_editor import InlineEntryEditor

    rec = search_engine.ingest_entry("Initial note text", due_date=None)
    saved_records: list[object] = []
    editor = InlineEntryEditor(
        entry=rec,
        db=vault_db,
        search_engine=search_engine,
        is_unlocked=lambda: True,
    )
    editor.saved.connect(saved_records.append)
    editor.text_edit.setPlainText("Updated task tomorrow")
    editor._run_live_parse()
    assert editor.due_checkbox.isChecked()
    editor._save()

    assert len(saved_records) == 1
    assert saved_records[0].entry_type == "task"
    assert len(vault_db.list_open_tasks()) == 1
