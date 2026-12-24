# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 Gaurav Mishra and Gemini 4 family.

"""Tabbed workspace lists for date-grouped Tasks and Notes and others."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date

from PySide6.QtCore import QSignalBlocker, Qt, QTimer, Signal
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
from search import SearchEngine
from ui.helpers import (
    SELECTABLE_TEXT_FLAGS,
    build_open_button,
    clear_layout,
    entry_type_name,
    format_timestamp,
    parse_iso_date,
)
from ui.inline_editor import InlineEntryEditor


def _swap_to_inline_editor(
    row_frame: QFrame,
    view_widget: QWidget,
    entry: EntryRecord,
    db: VaultDB,
    search_engine: SearchEngine | None,
    is_unlocked: Callable[[], bool],
    on_saved: Callable[[], None],
    on_locked: Callable[[], None],
) -> None:
    wrapper = row_frame.layout()
    if wrapper is None:
        return
    view_widget.hide()
    editor = InlineEntryEditor(
        entry=entry,
        db=db,
        search_engine=search_engine,
        is_unlocked=is_unlocked,
        parent=row_frame,
    )

    def _cleanup() -> None:
        editor.setParent(None)
        editor.deleteLater()
        view_widget.show()

    editor.cancelled.connect(_cleanup)
    editor.vault_locked.connect(on_locked)
    editor.saved.connect(lambda _updated: on_saved())
    wrapper.addWidget(editor)


class TasksPanel(QScrollArea):
    """Full-height date-grouped task checklist (Overdue / Today / Upcoming / Completed)."""

    count_changed = Signal(int)
    data_changed = Signal()
    vault_locked = Signal()

    def __init__(
        self,
        db: VaultDB,
        is_unlocked: Callable[[], bool],
        search_engine: SearchEngine | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._db = db
        self._search_engine = search_engine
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
            done_tasks = self._db.list_completed_tasks(limit=25)
        except VaultLockedError:
            self.vault_locked.emit()
            return

        self.count_changed.emit(len(open_tasks))

        if not open_tasks and not done_tasks:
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
            ("Completed", done_tasks),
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
        wrapper = QVBoxLayout(row_frame)
        wrapper.setContentsMargins(8, 6, 8, 6)
        wrapper.setSpacing(6)

        view_widget = QWidget()
        row_layout = QHBoxLayout(view_widget)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.setSpacing(8)

        is_done = str(entry.status or "open").lower() == "done"
        done_cb = QCheckBox()
        done_cb.setToolTip("Reopen task" if is_done else "Mark task done")
        with QSignalBlocker(done_cb):
            done_cb.setChecked(is_done)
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
        if is_done:
            b_font = QFont(body_lbl.font())
            b_font.setStrikeOut(True)
            body_lbl.setFont(b_font)
        row_layout.addWidget(body_lbl, stretch=1)

        edit_btn = QPushButton("Edit")
        edit_btn.setFixedWidth(56)
        edit_btn.clicked.connect(
            lambda _=False, rf=row_frame, vw=view_widget, ent=entry: _swap_to_inline_editor(
                rf,
                vw,
                ent,
                self._db,
                self._search_engine,
                self._is_unlocked,
                self._on_inline_saved,
                self.vault_locked.emit,
            )
        )
        row_layout.addWidget(edit_btn, alignment=Qt.AlignmentFlag.AlignTop)

        del_btn = QPushButton("Delete")
        del_btn.setFixedWidth(64)
        del_btn.clicked.connect(lambda _=False, eid=entry_id: self._delete_entry(eid))
        row_layout.addWidget(del_btn, alignment=Qt.AlignmentFlag.AlignTop)

        wrapper.addWidget(view_widget)
        return row_frame

    def _on_inline_saved(self) -> None:
        self.data_changed.emit()
        QTimer.singleShot(0, self.refresh)

    def _on_task_checked(self, entry_id: int, checked: bool) -> None:
        if not self._is_unlocked():
            return
        try:
            self._db.set_task_status(entry_id, checked)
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

    data_changed = Signal()
    vault_locked = Signal()

    def __init__(
        self,
        db: VaultDB,
        is_unlocked: Callable[[], bool],
        search_engine: SearchEngine | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._db = db
        self._search_engine = search_engine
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
        wrapper = QVBoxLayout(row_frame)
        wrapper.setContentsMargins(8, 6, 8, 6)
        wrapper.setSpacing(6)

        view_widget = QWidget()
        row_layout = QHBoxLayout(view_widget)
        row_layout.setContentsMargins(0, 0, 0, 0)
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
        edit_btn = QPushButton("Edit")
        edit_btn.setFixedWidth(56)
        edit_btn.clicked.connect(
            lambda _=False, rf=row_frame, vw=view_widget, ent=entry: _swap_to_inline_editor(
                rf,
                vw,
                ent,
                self._db,
                self._search_engine,
                self._is_unlocked,
                self._on_inline_saved,
                self.vault_locked.emit,
            )
        )
        row_layout.addWidget(edit_btn, alignment=Qt.AlignmentFlag.AlignTop)

        del_btn = QPushButton("Delete")
        del_btn.setFixedWidth(64)
        del_btn.clicked.connect(lambda _=False, eid=entry_id: self._delete_entry(eid))
        row_layout.addWidget(del_btn, alignment=Qt.AlignmentFlag.AlignTop)

        wrapper.addWidget(view_widget)
        return row_frame

    def _on_inline_saved(self) -> None:
        self.data_changed.emit()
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
