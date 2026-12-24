# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 Gaurav Mishra and Gemini 4 family.

"""Search widget for deterministic task SQL and hybrid FTS5/ONNX recall."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date

from PySide6.QtCore import QObject, QSignalBlocker, QThread, Qt, Signal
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

from db import EntryRecord, VaultDB, VaultLockedError
from search import SearchEngine, SearchHit, SearchResponse
from ui.helpers import (
    SELECTABLE_TEXT_FLAGS,
    build_copy_button,
    build_mailto_button,
    build_open_button,
    clear_layout,
    extract_hit_fields,
    extract_mailto_uri,
)
from ui.inline_editor import InlineEntryEditor


class _SearchWorker(QObject):
    """Runs SearchEngine.search() off the UI thread so SLM tokens stream live."""

    token_received = Signal(int, str)
    finished = Signal(int, object)
    vault_locked = Signal(int)
    failed = Signal(int, str)

    def __init__(
        self,
        generation: int,
        search_engine: SearchEngine,
        query: str,
        use_slm: bool,
    ) -> None:
        super().__init__()
        self._generation = generation
        self._search_engine = search_engine
        self._query = query
        self._use_slm = use_slm

    def run(self) -> None:
        try:
            resp = self._search_engine.search(
                self._query,
                ref_date=date.today(),
                limit=15,
                use_slm=self._use_slm,
                on_token=lambda tok: self.token_received.emit(self._generation, tok),
            )
            self.finished.emit(self._generation, resp)
        except VaultLockedError:
            self.vault_locked.emit(self._generation)
        except Exception as exc:
            self.failed.emit(self._generation, str(exc))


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
        self._search_generation = 0
        self._active_thread: QThread | None = None
        self._active_worker: _SearchWorker | None = None
        self._stream_label: QLabel | None = None
        self._stream_chunks: list[str] = []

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

        self.slm_checkbox = QCheckBox("SLM Summary")
        self.slm_checkbox.setToolTip(
            "Use on-demand local GGUF SLM (Route 3) if installed in data/models/"
        )
        search_bar.addWidget(self.slm_checkbox)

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
        self.search_results_container.setMinimumWidth(0)
        self.search_results_layout = QVBoxLayout(self.search_results_container)
        self.search_results_layout.setContentsMargins(6, 6, 6, 6)
        self.search_results_layout.setSpacing(6)
        self.search_scroll.setWidget(self.search_results_container)
        layout.addWidget(self.search_scroll, stretch=1)

    def clear_results(self) -> None:
        self._search_generation += 1
        self._stream_label = None
        self._stream_chunks.clear()
        self.search_input.clear()
        self.route_label.setText(
            "Enter a question or keyword to search your encrypted vault."
        )
        clear_layout(self.search_results_layout)
        self.search_results_layout.addStretch(1)

    def _ensure_stream_card(self) -> QLabel:
        if self._stream_label is not None:
            return self._stream_label
        clear_layout(self.search_results_layout)
        synth_frame = QFrame()
        synth_frame.setFrameShape(QFrame.Shape.StyledPanel)
        synth_frame.setStyleSheet(
            "QFrame { border: 1px solid #14b8a6; border-radius: 4px; "
            "background-color: rgba(20, 184, 166, 0.08); }"
        )
        synth_layout = QVBoxLayout(synth_frame)
        synth_layout.setContentsMargins(10, 8, 10, 8)
        synth_layout.setSpacing(4)

        synth_hdr = QLabel("SLM Summary (grounded on retrieved entries below)")
        h_font = QFont(synth_hdr.font())
        h_font.setBold(True)
        synth_hdr.setFont(h_font)
        synth_layout.addWidget(synth_hdr)

        synth_body = QLabel()
        synth_body.setTextFormat(Qt.TextFormat.PlainText)
        synth_body.setWordWrap(True)
        synth_body.setMinimumWidth(0)
        synth_body.setTextInteractionFlags(SELECTABLE_TEXT_FLAGS)
        synth_layout.addWidget(synth_body)

        self.search_results_layout.addWidget(synth_frame)
        self.search_results_layout.addStretch(1)
        self._stream_label = synth_body
        return synth_body

    def _run_search(self) -> None:
        if not self._is_unlocked():
            return
        query = self.search_input.text().strip()
        if not query:
            self.clear_results()
            return

        self._search_generation += 1
        gen = self._search_generation
        self._stream_label = None
        self._stream_chunks.clear()
        self.search_btn.setEnabled(False)
        self.route_label.setText("Searching...")

        thread = QThread(self)
        worker = _SearchWorker(
            generation=gen,
            search_engine=self._search_engine,
            query=query,
            use_slm=self.slm_checkbox.isChecked(),
        )
        worker.moveToThread(thread)

        thread.started.connect(worker.run)
        worker.token_received.connect(self._on_stream_token)
        worker.finished.connect(self._on_search_finished)
        worker.vault_locked.connect(self._on_search_vault_locked)
        worker.failed.connect(self._on_search_failed)

        for sig in (worker.finished, worker.vault_locked, worker.failed):
            sig.connect(thread.quit)
        thread.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)

        self._active_thread = thread
        self._active_worker = worker
        thread.start()

    def _on_stream_token(self, generation: int, token: str) -> None:
        if generation != self._search_generation or not self._is_unlocked():
            return
        if not self._stream_chunks:
            self.route_label.setText("Route: slm — streaming grounded answer...")
        self._stream_chunks.append(token)
        lbl = self._ensure_stream_card()
        lbl.setText("".join(self._stream_chunks).lstrip())

    def _on_search_finished(self, generation: int, resp_obj: object) -> None:
        if generation != self._search_generation:
            return
        self.search_btn.setEnabled(True)
        self._stream_label = None
        self._stream_chunks.clear()
        resp: SearchResponse = resp_obj  # type: ignore[assignment]
        self.route_label.setText(
            f"Route: {resp.route} — {resp.route_reason} ({len(resp.hits)} result"
            f"{'' if len(resp.hits) == 1 else 's'})"
        )
        self._render_hits(resp.hits, synthesis=resp.synthesis)

    def _on_search_vault_locked(self, generation: int) -> None:
        if generation != self._search_generation:
            return
        self.search_btn.setEnabled(True)
        self.vault_locked.emit()

    def _on_search_failed(self, generation: int, err: str) -> None:
        if generation != self._search_generation:
            return
        self.search_btn.setEnabled(True)
        QMessageBox.warning(self, "Search Failed", err)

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

    def _render_hits(self, hits: list[SearchHit], synthesis: str | None = None) -> None:
        clear_layout(self.search_results_layout)

        if synthesis:
            synth_frame = QFrame()
            synth_frame.setFrameShape(QFrame.Shape.StyledPanel)
            synth_frame.setStyleSheet(
                "QFrame { border: 1px solid #14b8a6; border-radius: 4px; "
                "background-color: rgba(20, 184, 166, 0.08); }"
            )
            synth_layout = QVBoxLayout(synth_frame)
            synth_layout.setContentsMargins(10, 8, 10, 8)
            synth_layout.setSpacing(4)

            synth_hdr = QLabel("SLM Summary (grounded on retrieved entries below)")
            h_font = QFont(synth_hdr.font())
            h_font.setBold(True)
            synth_hdr.setFont(h_font)
            synth_layout.addWidget(synth_hdr)

            synth_body = QLabel(synthesis)
            synth_body.setTextFormat(Qt.TextFormat.PlainText)
            synth_body.setWordWrap(True)
            synth_body.setTextInteractionFlags(SELECTABLE_TEXT_FLAGS)
            synth_layout.addWidget(synth_body)
            self.search_results_layout.addWidget(synth_frame)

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
            wrapper = QVBoxLayout(row_frame)
            wrapper.setContentsMargins(8, 6, 8, 6)
            wrapper.setSpacing(6)

            view_widget = QWidget()
            row_layout = QHBoxLayout(view_widget)
            row_layout.setContentsMargins(0, 0, 0, 0)
            row_layout.setSpacing(8)

            body_lbl = QLabel(body_text)
            body_lbl.setTextFormat(Qt.TextFormat.PlainText)
            body_lbl.setWordWrap(True)
            body_lbl.setMinimumWidth(0)
            body_lbl.setTextInteractionFlags(SELECTABLE_TEXT_FLAGS)
            body_lbl.setSizePolicy(
                QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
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
            if entry_type == "TASK":
                mailto_uri = extract_mailto_uri(body_text)
                if mailto_uri:
                    row_layout.addWidget(
                        build_mailto_button(mailto_uri),
                        alignment=Qt.AlignmentFlag.AlignTop,
                    )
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
            if isinstance(entry_obj, EntryRecord):
                edit_btn = QPushButton("Edit")
                edit_btn.setFixedWidth(56)
                edit_btn.clicked.connect(
                    lambda _=False, rf=row_frame, vw=view_widget, ent=entry_obj: self._edit_hit_inline(
                        rf, vw, ent
                    )
                )
                row_layout.addWidget(edit_btn, alignment=Qt.AlignmentFlag.AlignTop)

            wrapper.addWidget(view_widget)
            self.search_results_layout.addWidget(row_frame)

        self.search_results_layout.addStretch(1)

    def _edit_hit_inline(
        self,
        row_frame: QFrame,
        view_widget: QWidget,
        entry: EntryRecord,
    ) -> None:
        wrapper = row_frame.layout()
        if wrapper is None:
            return
        view_widget.hide()
        editor = InlineEntryEditor(
            entry=entry,
            db=self._db,
            search_engine=self._search_engine,
            is_unlocked=self._is_unlocked,
            parent=row_frame,
        )

        def _cleanup() -> None:
            editor.setParent(None)
            editor.deleteLater()
            view_widget.show()

        def _on_saved(_updated: object) -> None:
            self.data_changed.emit()
            self._run_search()

        editor.cancelled.connect(_cleanup)
        editor.vault_locked.connect(self.vault_locked.emit)
        editor.saved.connect(_on_saved)
        wrapper.addWidget(editor)
