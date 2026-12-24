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
    QVBoxLayout,
    QWidget,
)

from db import EntryRecord, VaultDB, VaultLockedError
from ui.helpers import (
    SELECTABLE_TEXT_FLAGS,
    build_open_button,
    clear_layout,
    entry_type_name,
    format_timestamp,
    parse_iso_date,
)


class TasksPanel(QScrollArea):
    """Full-height date-grouped open task checklist (Overdue / Today / Upcoming)."""

    count_changed = Signal(int)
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
        self.setWidgetResizable(True)

        self._container = QWidget()
        self._container.setMinimumWidth(0)
        self.tasks_layout = QVBoxLayout(self._container)
        self.tasks_layout.setContentsMargins(10, 10, 10, 10)
        self.tasks_layout.setSpacing(6)
        self.setWidget(self._container)

    def clear_tasks(self) -> None:
        clear_layout(self.tasks_layout)
        self.count_changed.emit(0)

    def refresh(self) -> None:
        if not self._is_unlocked():
            return
        clear_layout(self.tasks_layout)
        try:
            open_tasks = self._db.list_open_tasks()
        except VaultLockedError:
            self.vault_locked.emit()
            return

        self.count_changed.emit(len(open_tasks))

        if not open_tasks:
            empty = QLabel("No open tasks. Add an entry with a due date in Capture & Search.")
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


class NotesPanel(QScrollArea):
    """Full-height list of recent non-task entries (notes, links, file references)."""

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
        self.setWidgetResizable(True)

        self._container = QWidget()
        self._container.setMinimumWidth(0)
        self.notes_layout = QVBoxLayout(self._container)
        self.notes_layout.setContentsMargins(10, 10, 10, 10)
        self.notes_layout.setSpacing(6)
        self.setWidget(self._container)

    def clear_notes(self) -> None:
        clear_layout(self.notes_layout)

    def refresh(self) -> None:
        if not self._is_unlocked():
            return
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
