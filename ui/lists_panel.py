# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 Gaurav Mishra and Gemini 4 family.

"""Tabbed workspace lists for date-grouped Tasks and Notes and others."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from db import EntryRecord, VaultDB, VaultLockedError
from ui.helpers import (
    SELECTABLE_TEXT_FLAGS,
    clear_layout,
    entry_type_name,
    format_timestamp,
    parse_iso_date,
)


class ListsPanel(QTabWidget):
    """Displays open tasks (Overdue / Today / Upcoming) and recent non-task entries."""

    vault_locked = Signal()

    def __init__(
        self,
        db: VaultDB,
        is_unlocked: Callable[[], bool],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._db = db
        self._is_unlocked = is_unlocked

        # Tab 1: Tasks (Overdue / Today / Upcoming)
        self.tasks_scroll = QScrollArea()
        self.tasks_scroll.setWidgetResizable(True)
        self.tasks_container = QWidget()
        self.tasks_layout = QVBoxLayout(self.tasks_container)
        self.tasks_layout.setContentsMargins(8, 8, 8, 8)
        self.tasks_layout.setSpacing(6)
        self.tasks_scroll.setWidget(self.tasks_container)
        self.addTab(self.tasks_scroll, "Tasks (0)")
        self.setTabToolTip(0, "Tasks (Overdue / Today / Upcoming)")

        # Tab 2: Notes and others
        self.notes_scroll = QScrollArea()
        self.notes_scroll.setWidgetResizable(True)
        self.notes_container = QWidget()
        self.notes_layout = QVBoxLayout(self.notes_container)
        self.notes_layout.setContentsMargins(8, 8, 8, 8)
        self.notes_layout.setSpacing(6)
        self.notes_scroll.setWidget(self.notes_container)
        self.addTab(self.notes_scroll, "Notes and others")

    def clear_lists(self) -> None:
        clear_layout(self.tasks_layout)
        clear_layout(self.notes_layout)
        self.setTabText(0, "Tasks (0)")

    def refresh(self) -> None:
        if not self._is_unlocked():
            return
        self._refresh_tasks_tab()
        self._refresh_notes_tab()

    def _refresh_tasks_tab(self) -> None:
        clear_layout(self.tasks_layout)
        try:
            open_tasks = self._db.list_open_tasks()
        except VaultLockedError:
            self.vault_locked.emit()
            return

        self.setTabText(0, f"Tasks ({len(open_tasks)})")

        if not open_tasks:
            empty = QLabel("No open tasks. Add an entry with a due date above.")
            empty.setTextFormat(Qt.TextFormat.PlainText)
            self.tasks_layout.addWidget(empty)
            self.tasks_layout.addStretch(1)
            return

        today = date.today()
        overdue: list[EntryRecord] = []
        due_today: list[EntryRecord] = []
        upcoming: list[EntryRecord] = []

        for task in open_tasks:
            d = parse_iso_date(task.due_date)
            if d is not None and d < today:
                overdue.append(task)
            elif d == today:
                due_today.append(task)
            else:
                upcoming.append(task)

        sections: list[tuple[str, list[EntryRecord]]] = [
            ("Overdue", overdue),
            ("Today", due_today),
            ("Upcoming", upcoming),
        ]

        for title, items in sections:
            if not items:
                continue
            header = QLabel(f"{title} ({len(items)})")
            h_font = QFont(header.font())
            h_font.setBold(True)
            header.setFont(h_font)
            self.tasks_layout.addWidget(header)

            for entry in items:
                self.tasks_layout.addWidget(self._build_task_row(entry))

        self.tasks_layout.addStretch(1)

    def _build_task_row(self, entry: EntryRecord) -> QFrame:
        row_frame = QFrame()
        row_frame.setFrameShape(QFrame.Shape.StyledPanel)
        row_layout = QHBoxLayout(row_frame)
        row_layout.setContentsMargins(8, 6, 8, 6)
        row_layout.setSpacing(8)

        done_cb = QCheckBox()
        done_cb.setToolTip("Mark task done")
        entry_id = int(entry.id)
        done_cb.toggled.connect(
            lambda checked, eid=entry_id: self._on_task_checked(eid, checked)
        )
        row_layout.addWidget(done_cb, alignment=Qt.AlignmentFlag.AlignTop)

        due_text = str(entry.due_date) if entry.due_date else "No date"
        due_badge = QLabel(due_text)
        due_badge.setTextFormat(Qt.TextFormat.PlainText)
        due_badge.setStyleSheet(
            "QLabel { border: 1px solid palette(mid); border-radius: 4px; "
            "padding: 2px 6px; font-weight: 600; }"
        )
        row_layout.addWidget(due_badge, alignment=Qt.AlignmentFlag.AlignTop)

        body_lbl = QLabel(entry.body_text)
        body_lbl.setTextFormat(Qt.TextFormat.PlainText)
        body_lbl.setWordWrap(True)
        body_lbl.setTextInteractionFlags(SELECTABLE_TEXT_FLAGS)
        body_lbl.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        row_layout.addWidget(body_lbl, stretch=1)

        del_btn = QPushButton("Delete")
        del_btn.setFixedWidth(64)
        del_btn.clicked.connect(lambda _=False, eid=entry_id: self._delete_entry(eid))
        row_layout.addWidget(del_btn, alignment=Qt.AlignmentFlag.AlignTop)

        return row_frame

    def _refresh_notes_tab(self) -> None:
        clear_layout(self.notes_layout)
        try:
            entries = self._db.list_recent_entries(limit=50, include_tasks=False)
        except VaultLockedError:
            self.vault_locked.emit()
            return

        if not entries:
            empty = QLabel("No notes, links, or file references saved yet.")
            empty.setTextFormat(Qt.TextFormat.PlainText)
            self.notes_layout.addWidget(empty)
            self.notes_layout.addStretch(1)
            return

        for entry in entries:
            self.notes_layout.addWidget(self._build_note_row(entry))

        self.notes_layout.addStretch(1)

    def _build_note_row(self, entry: EntryRecord) -> QFrame:
        row_frame = QFrame()
        row_frame.setFrameShape(QFrame.Shape.StyledPanel)
        row_layout = QHBoxLayout(row_frame)
        row_layout.setContentsMargins(8, 6, 8, 6)
        row_layout.setSpacing(8)

        tag_lbl = QLabel(f"[{entry_type_name(entry.entry_type)}]")
        tag_lbl.setTextFormat(Qt.TextFormat.PlainText)
        t_font = QFont(tag_lbl.font())
        t_font.setBold(True)
        tag_lbl.setFont(t_font)
        row_layout.addWidget(tag_lbl, alignment=Qt.AlignmentFlag.AlignTop)

        ts_text = format_timestamp(entry.created_at)
        if ts_text:
            ts_lbl = QLabel(ts_text)
            ts_lbl.setTextFormat(Qt.TextFormat.PlainText)
            row_layout.addWidget(ts_lbl, alignment=Qt.AlignmentFlag.AlignTop)

        body_lbl = QLabel(entry.body_text)
        body_lbl.setTextFormat(Qt.TextFormat.PlainText)
        body_lbl.setWordWrap(True)
        body_lbl.setTextInteractionFlags(SELECTABLE_TEXT_FLAGS)
        body_lbl.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        row_layout.addWidget(body_lbl, stretch=1)

        entry_id = int(entry.id)
        del_btn = QPushButton("Delete")
        del_btn.setFixedWidth(64)
        del_btn.clicked.connect(lambda _=False, eid=entry_id: self._delete_entry(eid))
        row_layout.addWidget(del_btn, alignment=Qt.AlignmentFlag.AlignTop)

        return row_frame

    def _on_task_checked(self, entry_id: int, checked: bool) -> None:
        if not checked or not self._is_unlocked():
            return
        try:
            self._db.set_task_status(entry_id, True)
        except VaultLockedError:
            self.vault_locked.emit()
            return
        except Exception as exc:
            QMessageBox.warning(self, "Task Update Failed", str(exc))
            return
        QTimer.singleShot(0, self.refresh)

    def _delete_entry(self, entry_id: int) -> None:
        if not self._is_unlocked():
            return
        try:
            self._db.delete_entry(entry_id)
        except VaultLockedError:
            self.vault_locked.emit()
            return
        except Exception as exc:
            QMessageBox.warning(self, "Delete Failed", str(exc))
            return
        QTimer.singleShot(0, self.refresh)
