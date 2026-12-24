# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 Gaurav Mishra and Gemini 4 family.

"""Search widget for deterministic task SQL and hybrid FTS5/ONNX recall."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from db import VaultDB, VaultLockedError
from search import SearchEngine, SearchHit, SearchResponse
from ui.helpers import (
    SELECTABLE_TEXT_FLAGS,
    build_copy_button,
    build_open_button,
    clear_layout,
    extract_hit_fields,
)


class SearchPanel(QGroupBox):
    """Search bar and verbatim results list with Copy and task completion controls."""

    data_changed = Signal()
    vault_locked = Signal()

    def __init__(
        self,
        db: VaultDB,
        search_engine: SearchEngine,
        is_unlocked: Callable[[], bool],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__("Search", parent)
        self._db = db
        self._search_engine = search_engine
        self._is_unlocked = is_unlocked

        layout = QVBoxLayout(self)
        layout.setSpacing(6)

        search_bar = QHBoxLayout()
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText(
            "Ask e.g. 'Do I have any task for today?' or 'Personal Bank'..."
        )
        self.search_input.returnPressed.connect(self._run_search)
        search_bar.addWidget(self.search_input, stretch=1)

        self.search_btn = QPushButton("Search")
        self.search_btn.clicked.connect(self._run_search)
        search_bar.addWidget(self.search_btn)

        self.search_clear_btn = QPushButton("Clear")
        self.search_clear_btn.clicked.connect(self.clear_results)
        search_bar.addWidget(self.search_clear_btn)
        layout.addLayout(search_bar)

        self.route_label = QLabel(
            "Enter a question or keyword to search your encrypted vault."
        )
        self.route_label.setTextFormat(Qt.TextFormat.PlainText)
        self.route_label.setWordWrap(True)
        layout.addWidget(self.route_label)

        self.search_scroll = QScrollArea()
        self.search_scroll.setWidgetResizable(True)
        self.search_results_container = QWidget()
        self.search_results_layout = QVBoxLayout(self.search_results_container)
        self.search_results_layout.setContentsMargins(6, 6, 6, 6)
        self.search_results_layout.setSpacing(6)
        self.search_scroll.setWidget(self.search_results_container)
        layout.addWidget(self.search_scroll, stretch=1)

    def clear_results(self) -> None:
        self.search_input.clear()
        self.route_label.setText(
            "Enter a question or keyword to search your encrypted vault."
        )
        clear_layout(self.search_results_layout)
        self.search_results_layout.addStretch(1)

    def _run_search(self) -> None:
        if not self._is_unlocked():
            return
        query = self.search_input.text().strip()
        if not query:
            self.clear_results()
            return

        self.search_btn.setEnabled(False)
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            resp: SearchResponse = self._search_engine.search(
                query, ref_date=date.today(), limit=15
            )
        except VaultLockedError:
            self.vault_locked.emit()
            return
        except Exception as exc:
            QMessageBox.warning(self, "Search Failed", str(exc))
            return
        finally:
            QApplication.restoreOverrideCursor()
            self.search_btn.setEnabled(True)

        self.route_label.setText(
            f"Route: {resp.route} — {resp.route_reason} ({len(resp.hits)} result"
            f"{'' if len(resp.hits) == 1 else 's'})"
        )
        self._render_hits(resp.hits)

    def _on_search_task_toggled(
        self,
        entry_id: int,
        checked: bool,
        body_lbl: QLabel,
    ) -> None:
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

        font = QFont(body_lbl.font())
        font.setStrikeOut(checked)
        body_lbl.setFont(font)
        self.data_changed.emit()

    def _render_hits(self, hits: list[SearchHit]) -> None:
        clear_layout(self.search_results_layout)

        if not hits:
            empty = QLabel("No matching entries found.")
            empty.setTextFormat(Qt.TextFormat.PlainText)
            empty.setTextInteractionFlags(SELECTABLE_TEXT_FLAGS)
            self.search_results_layout.addWidget(empty)
            self.search_results_layout.addStretch(1)
            return

        for hit in hits:
            entry_id, body_text, entry_type, due_str, status, score = (
                extract_hit_fields(hit)
            )
            hit_source = str(getattr(hit, "source", ""))
            row_frame = QFrame()
            row_frame.setFrameShape(QFrame.Shape.StyledPanel)
            row_layout = QHBoxLayout(row_frame)
            row_layout.setContentsMargins(8, 6, 8, 6)
            row_layout.setSpacing(8)

            body_lbl = QLabel(body_text)
            body_lbl.setTextFormat(Qt.TextFormat.PlainText)
            body_lbl.setWordWrap(True)
            body_lbl.setTextInteractionFlags(SELECTABLE_TEXT_FLAGS)
            body_lbl.setSizePolicy(
                QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
            )

            if entry_type == "TASK" and isinstance(entry_id, int):
                is_done = str(status or "open").lower() == "done"
                done_cb = QCheckBox()
                done_cb.setToolTip("Mark task done")
                with QSignalBlocker(done_cb):
                    done_cb.setChecked(is_done)
                if is_done:
                    font = QFont(body_lbl.font())
                    font.setStrikeOut(True)
                    body_lbl.setFont(font)
                done_cb.toggled.connect(
                    lambda checked, eid=int(entry_id), lbl=body_lbl: self._on_search_task_toggled(
                        eid, checked, lbl
                    )
                )
                row_layout.addWidget(done_cb, alignment=Qt.AlignmentFlag.AlignTop)

                due_badge = QLabel(due_str if due_str else "No date")
                due_badge.setTextFormat(Qt.TextFormat.PlainText)
                due_badge.setStyleSheet(
                    "QLabel { border: 1px solid palette(mid); border-radius: 4px; "
                    "padding: 2px 6px; font-weight: 600; }"
                )
                row_layout.addWidget(due_badge, alignment=Qt.AlignmentFlag.AlignTop)
            else:
                tag_lbl = QLabel(f"[{entry_type}]")
                tag_lbl.setTextFormat(Qt.TextFormat.PlainText)
                t_font = QFont(tag_lbl.font())
                t_font.setBold(True)
                tag_lbl.setFont(t_font)
                row_layout.addWidget(tag_lbl, alignment=Qt.AlignmentFlag.AlignTop)

            if score is not None and hit_source != "sql_task":
                pct = int(round(max(0.0, min(1.0, float(score))) * 100))
                score_lbl = QLabel(f"{pct}%")
                score_lbl.setTextFormat(Qt.TextFormat.PlainText)
                score_lbl.setToolTip("Relevance match")
                score_lbl.setStyleSheet(
                    "QLabel { border: 1px solid palette(mid); border-radius: 4px; "
                    "padding: 2px 6px; }"
                )
                row_layout.addWidget(score_lbl, alignment=Qt.AlignmentFlag.AlignTop)

            row_layout.addWidget(body_lbl, stretch=1)
            entry_obj = getattr(hit, "entry", None)
            source_ref = getattr(entry_obj, "source_ref", None)
            if source_ref:
                open_type = "FILE_REF" if str(source_ref).startswith(("/", "~", "./")) else "LINK"
                row_layout.addWidget(
                    build_open_button(str(source_ref), open_type),
                    alignment=Qt.AlignmentFlag.AlignTop,
                )
            row_layout.addWidget(
                build_copy_button(body_text),
                alignment=Qt.AlignmentFlag.AlignTop,
            )

            self.search_results_layout.addWidget(row_frame)

        self.search_results_layout.addStretch(1)
