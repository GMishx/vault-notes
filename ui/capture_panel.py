# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 Gaurav Mishra and Gemini 4 family.

"""Quick Capture widget with live debounced date extraction and manual override."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QDate, QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDateEdit,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from db import VaultLockedError
from parser import ParseResult, parse_entry
from search import SearchEngine
from ui.helpers import (
    LOW_CONFIDENCE_THRESHOLD,
    entry_type_name,
    non_task_type_name,
    parse_iso_date,
)


class CapturePanel(QGroupBox):
    """Capture box supporting live date detection and the due_date <=> task invariant."""

    entry_saved = Signal()
    vault_locked = Signal()

    def __init__(
        self,
        search_engine: SearchEngine,
        is_unlocked: Callable[[], bool],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__("Quick Capture", parent)
        self._search_engine = search_engine
        self._is_unlocked = is_unlocked
        self._user_overrode_date = False
        self._last_parse: ParseResult | None = None

        self._parse_timer = QTimer(self)
        self._parse_timer.setSingleShot(True)
        self._parse_timer.setInterval(250)
        self._parse_timer.timeout.connect(self._run_live_parse)

        layout = QVBoxLayout(self)
        layout.setSpacing(8)

        self.capture_edit = QPlainTextEdit()
        self.capture_edit.setPlaceholderText(
            "Type a note, link, file path, or dated task "
            "(e.g. 'Perform the backup tomorrow')...  [Ctrl+Enter to save]"
        )
        self.capture_edit.setFixedHeight(85)
        self.capture_edit.textChanged.connect(self._on_text_changed)
        layout.addWidget(self.capture_edit)

        for seq in ("Ctrl+Return", "Ctrl+Enter"):
            shortcut = QShortcut(QKeySequence(seq), self)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(self._save_capture)

        bar_row = QHBoxLayout()
        bar_row.setSpacing(8)

        self.type_badge = QLabel("NOTE")
        self.type_badge.setTextFormat(Qt.TextFormat.PlainText)
        bar_row.addWidget(self.type_badge)
        bar_row.addStretch(1)

        self.due_checkbox = QCheckBox("Due Date (Task)")
        self.due_checkbox.toggled.connect(self._on_due_checkbox_toggled)
        bar_row.addWidget(self.due_checkbox)

        self.date_edit = QDateEdit(QDate.currentDate())
        self.date_edit.setCalendarPopup(True)
        self.date_edit.setDisplayFormat("yyyy-MM-dd")
        self.date_edit.dateChanged.connect(self._on_date_edit_changed)
        bar_row.addWidget(self.date_edit)

        self.clear_date_btn = QPushButton("Clear Date")
        self.clear_date_btn.clicked.connect(self._on_clear_date_clicked)
        bar_row.addWidget(self.clear_date_btn)

        self.save_btn = QPushButton("Save Entry")
        self.save_btn.setDefault(True)
        self.save_btn.clicked.connect(self._save_capture)
        bar_row.addWidget(self.save_btn)

        layout.addLayout(bar_row)
        self.reset_controls(clear_text=False)

    def focus_input(self) -> None:
        self.capture_edit.setFocus()

    def stop_timer(self) -> None:
        self._parse_timer.stop()

    def _set_badge_style(self, text: str, kind: str = "neutral") -> None:
        self.type_badge.setText(text)
        if kind == "warning":
            self.type_badge.setStyleSheet(
                "QLabel { border: 1px solid #f59e0b; border-radius: 4px; "
                "background-color: rgba(245, 158, 11, 0.18); padding: 3px 8px; font-weight: 600; }"
            )
        elif kind == "task":
            self.type_badge.setStyleSheet(
                "QLabel { border: 1px solid #14b8a6; border-radius: 4px; "
                "background-color: rgba(20, 184, 166, 0.14); padding: 3px 8px; font-weight: 600; }"
            )
        else:
            self.type_badge.setStyleSheet(
                "QLabel { border: 1px solid palette(mid); border-radius: 4px; "
                "padding: 3px 8px; font-weight: 600; }"
            )

    def reset_controls(self, clear_text: bool = False) -> None:
        self._parse_timer.stop()
        self._user_overrode_date = False
        self._last_parse = None
        if clear_text:
            with QSignalBlocker(self.capture_edit):
                self.capture_edit.clear()
        with QSignalBlocker(self.due_checkbox), QSignalBlocker(self.date_edit):
            self.due_checkbox.setChecked(False)
            self.date_edit.setDate(QDate.currentDate())
        self.clear_date_btn.setEnabled(False)
        self._set_badge_style("NOTE", "neutral")

    def _update_manual_override_badge(self) -> None:
        text = self.capture_edit.toPlainText().strip()
        if self.due_checkbox.isChecked():
            self._set_badge_style("TASK (manual override)", "task")
        else:
            non_task = non_task_type_name(text) if text else "NOTE"
            self._set_badge_style(f"{non_task} (manual override)", "neutral")

    def _on_text_changed(self) -> None:
        text = self.capture_edit.toPlainText().strip()
        if not text:
            self.reset_controls(clear_text=False)
            return
        self._parse_timer.start()

    def _run_live_parse(self) -> None:
        text = self.capture_edit.toPlainText().strip()
        if not text:
            if not self._user_overrode_date:
                self.reset_controls(clear_text=False)
            else:
                self._update_manual_override_badge()
            return

        parsed = parse_entry(text)
        self._last_parse = parsed

        if self._user_overrode_date:
            self._update_manual_override_badge()
            return

        detected_date = parse_iso_date(parsed.due_date)
        with QSignalBlocker(self.due_checkbox), QSignalBlocker(self.date_edit):
            if detected_date is not None:
                self.due_checkbox.setChecked(True)
                self.date_edit.setDate(
                    QDate(detected_date.year, detected_date.month, detected_date.day)
                )
                self.clear_date_btn.setEnabled(True)
            else:
                self.due_checkbox.setChecked(False)
                self.date_edit.setDate(QDate.currentDate())
                self.clear_date_btn.setEnabled(False)

        et_name = entry_type_name(parsed.entry_type)
        if detected_date is not None:
            pct = int(round(parsed.date_confidence * 100))
            if parsed.date_confidence < LOW_CONFIDENCE_THRESHOLD:
                self._set_badge_style(
                    f"⚠ Low date confidence ({pct}%) — please verify due date",
                    "warning",
                )
            else:
                self._set_badge_style(f"TASK • Confidence: {pct}%", "task")
        else:
            self._set_badge_style(et_name, "neutral")

    def _on_due_checkbox_toggled(self, checked: bool) -> None:
        self._user_overrode_date = True
        self.clear_date_btn.setEnabled(checked)
        self._update_manual_override_badge()

    def _on_date_edit_changed(self, _new_date: QDate) -> None:
        self._user_overrode_date = True
        with QSignalBlocker(self.due_checkbox):
            self.due_checkbox.setChecked(True)
        self.clear_date_btn.setEnabled(True)
        self._update_manual_override_badge()

    def _on_clear_date_clicked(self) -> None:
        self._user_overrode_date = True
        with QSignalBlocker(self.due_checkbox), QSignalBlocker(self.date_edit):
            self.due_checkbox.setChecked(False)
            self.date_edit.setDate(QDate.currentDate())
        self.clear_date_btn.setEnabled(False)
        self._update_manual_override_badge()

    def _save_capture(self) -> None:
        if not self._is_unlocked():
            return

        raw_text = self.capture_edit.toPlainText().strip()
        if not raw_text:
            return

        if self._parse_timer.isActive() and not self._user_overrode_date:
            self._parse_timer.stop()
            self._run_live_parse()

        if self.due_checkbox.isChecked():
            due_date_iso: str | None = self.date_edit.date().toString("yyyy-MM-dd")
            if self._user_overrode_date:
                confidence = 1.0
            elif self._last_parse is not None and self._last_parse.due_date is not None:
                confidence = float(self._last_parse.date_confidence)
            else:
                confidence = 1.0
        else:
            due_date_iso = None
            confidence = 1.0

        self.save_btn.setEnabled(False)
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            self._search_engine.ingest_entry(raw_text, due_date_iso, confidence)
        except VaultLockedError:
            self.vault_locked.emit()
            return
        except Exception as exc:
            QMessageBox.warning(self, "Failed to Save Entry", str(exc))
            return
        finally:
            QApplication.restoreOverrideCursor()
            self.save_btn.setEnabled(True)

        self.reset_controls(clear_text=True)
        self.entry_saved.emit()
        self.capture_edit.setFocus()
