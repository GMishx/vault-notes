# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 Gaurav Mishra and Gemini 4 family.

"""Reusable inline entry editor widget for Tasks, Notes, and Search rows."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QDate, QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDateEdit,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from db import EntryRecord, VaultDB, VaultLockedError
from parser import ParseResult, parse_entry
from search import SearchEngine
from ui.helpers import (
    LOW_CONFIDENCE_THRESHOLD,
    entry_type_name,
    non_task_type_name,
    parse_iso_date,
)


class InlineEntryEditor(QWidget):
    """Inline editor swapping into a row frame to edit text and due date."""

    saved = Signal(object)
    cancelled = Signal()
    vault_locked = Signal()

    def __init__(
        self,
        entry: EntryRecord,
        db: VaultDB,
        search_engine: SearchEngine | None,
        is_unlocked: Callable[[], bool],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._entry = entry
        self._db = db
        self._search_engine = search_engine
        self._is_unlocked = is_unlocked
        self._user_overrode_date = True
        self._last_parse: ParseResult | None = None

        self._parse_timer = QTimer(self)
        self._parse_timer.setSingleShot(True)
        self._parse_timer.setInterval(250)
        self._parse_timer.timeout.connect(self._run_live_parse)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        self.text_edit = QPlainTextEdit(entry.body_text)
        self.text_edit.setFixedHeight(72)
        self.text_edit.textChanged.connect(self._on_text_changed)
        layout.addWidget(self.text_edit)

        for seq in ("Ctrl+Return", "Ctrl+Enter"):
            shortcut = QShortcut(QKeySequence(seq), self)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(self._save)

        esc_shortcut = QShortcut(QKeySequence("Escape"), self)
        esc_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        esc_shortcut.activated.connect(self.cancelled.emit)

        bar = QHBoxLayout()
        bar.setSpacing(8)

        self.type_badge = QLabel(entry_type_name(entry.entry_type))
        self.type_badge.setTextFormat(Qt.TextFormat.PlainText)
        bar.addWidget(self.type_badge)
        bar.addStretch(1)

        self.due_checkbox = QCheckBox("Due Date (Task)")
        initial_due = parse_iso_date(entry.due_date)
        self.date_edit = QDateEdit(
            QDate(initial_due.year, initial_due.month, initial_due.day)
            if initial_due is not None
            else QDate.currentDate()
        )
        self.date_edit.setCalendarPopup(True)
        self.date_edit.setDisplayFormat("yyyy-MM-dd")

        with QSignalBlocker(self.due_checkbox), QSignalBlocker(self.date_edit):
            self.due_checkbox.setChecked(initial_due is not None)

        self.due_checkbox.toggled.connect(self._on_due_toggled)
        self.date_edit.dateChanged.connect(self._on_date_changed)
        bar.addWidget(self.due_checkbox)
        bar.addWidget(self.date_edit)

        self.clear_date_btn = QPushButton("Clear Date")
        self.clear_date_btn.setEnabled(initial_due is not None)
        self.clear_date_btn.clicked.connect(self._on_clear_date)
        bar.addWidget(self.clear_date_btn)

        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.clicked.connect(self.cancelled.emit)
        bar.addWidget(self.cancel_btn)

        self.save_btn = QPushButton("Save")
        self.save_btn.setDefault(True)
        self.save_btn.clicked.connect(self._save)
        bar.addWidget(self.save_btn)

        layout.addLayout(bar)
        self._set_badge(
            "TASK" if initial_due is not None else entry_type_name(entry.entry_type),
            "task" if initial_due is not None else "neutral",
        )
        self.text_edit.setFocus()

    def _set_badge(self, text: str, kind: str = "neutral") -> None:
        self.type_badge.setText(text)
        if kind == "warning":
            self.type_badge.setStyleSheet(
                "QLabel { border: 1px solid #f59e0b; border-radius: 4px; "
                "background-color: rgba(245, 158, 11, 0.18); padding: 2px 6px; font-weight: 600; }"
            )
        elif kind == "task":
            self.type_badge.setStyleSheet(
                "QLabel { border: 1px solid #14b8a6; border-radius: 4px; "
                "background-color: rgba(20, 184, 166, 0.14); padding: 2px 6px; font-weight: 600; }"
            )
        else:
            self.type_badge.setStyleSheet(
                "QLabel { border: 1px solid palette(mid); border-radius: 4px; "
                "padding: 2px 6px; font-weight: 600; }"
            )

    def _on_text_changed(self) -> None:
        self._user_overrode_date = False
        self._parse_timer.start()

    def _run_live_parse(self) -> None:
        text = self.text_edit.toPlainText().strip()
        if not text:
            self._set_badge("NOTE", "neutral")
            return
        parsed = parse_entry(text)
        self._last_parse = parsed
        if self._user_overrode_date:
            return
        detected = parse_iso_date(parsed.due_date)
        with QSignalBlocker(self.due_checkbox), QSignalBlocker(self.date_edit):
            if detected is not None:
                self.due_checkbox.setChecked(True)
                self.date_edit.setDate(QDate(detected.year, detected.month, detected.day))
                self.clear_date_btn.setEnabled(True)
            else:
                self.due_checkbox.setChecked(False)
                self.clear_date_btn.setEnabled(False)
        if detected is not None:
            pct = int(round(parsed.date_confidence * 100))
            if parsed.date_confidence < LOW_CONFIDENCE_THRESHOLD:
                self._set_badge(f"⚠ Low date confidence ({pct}%)", "warning")
            else:
                self._set_badge(f"TASK • Confidence: {pct}%", "task")
        else:
            self._set_badge(entry_type_name(parsed.entry_type), "neutral")

    def _on_due_toggled(self, checked: bool) -> None:
        self._user_overrode_date = True
        self.clear_date_btn.setEnabled(checked)
        if checked:
            self._set_badge("TASK (manual)", "task")
        else:
            text = self.text_edit.toPlainText().strip()
            self._set_badge(non_task_type_name(text) if text else "NOTE", "neutral")

    def _on_date_changed(self, _d: QDate) -> None:
        self._user_overrode_date = True
        with QSignalBlocker(self.due_checkbox):
            self.due_checkbox.setChecked(True)
        self.clear_date_btn.setEnabled(True)
        self._set_badge("TASK (manual)", "task")

    def _on_clear_date(self) -> None:
        self._user_overrode_date = True
        with QSignalBlocker(self.due_checkbox), QSignalBlocker(self.date_edit):
            self.due_checkbox.setChecked(False)
            self.date_edit.setDate(QDate.currentDate())
        self.clear_date_btn.setEnabled(False)
        text = self.text_edit.toPlainText().strip()
        self._set_badge(non_task_type_name(text) if text else "NOTE", "neutral")

    def _save(self) -> None:
        if not self._is_unlocked():
            return
        new_text = self.text_edit.toPlainText().strip()
        if not new_text:
            QMessageBox.warning(self, "Invalid Entry", "Entry text cannot be empty.")
            return

        if self._parse_timer.isActive() and not self._user_overrode_date:
            self._parse_timer.stop()
            self._run_live_parse()

        if self.due_checkbox.isChecked():
            due_iso: str | None = self.date_edit.date().toString("yyyy-MM-dd")
            conf = (
                1.0
                if self._user_overrode_date or self._last_parse is None
                else float(self._last_parse.date_confidence)
            )
        else:
            due_iso = None
            conf = 1.0

        self.save_btn.setEnabled(False)
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            if self._search_engine is not None:
                updated = self._search_engine.update_entry(
                    self._entry.id, new_text, due_iso, conf
                )
            else:
                updated = self._db.update_entry(
                    self._entry.id, new_text, due_iso, conf
                )
        except VaultLockedError:
            self.vault_locked.emit()
            return
        except Exception as exc:
            QMessageBox.warning(self, "Save Failed", str(exc))
            return
        finally:
            QApplication.restoreOverrideCursor()
            self.save_btn.setEnabled(True)

        self.saved.emit(updated)
