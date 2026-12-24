# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 Gaurav Mishra and Gemini 4 family.

"""Main window orchestrating lock/unlock flows, tray lifecycle, and UI panels."""

from __future__ import annotations

import logging

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QCloseEvent, QFont
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QSystemTrayIcon,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from db import VaultDB, VaultLockedError, VaultUnlockError
from export import export_encrypted_backup, export_markdown_to_file
from keyring_auth import (
    clear_saved_passphrase,
    get_saved_passphrase,
    save_passphrase,
)
from search import SearchEngine
from ui.capture_panel import CapturePanel
from ui.dialogs import PassphraseDialog
from ui.helpers import make_vault_icon
from ui.lists_panel import NotesPanel, TasksPanel
from ui.search_panel import SearchPanel
from ui.tray import VaultTrayController

logger = logging.getLogger(__name__)


class MainWindow(QMainWindow):
    """Main desktop workspace and KDE Plasma system tray controller."""

    def __init__(
        self,
        db: VaultDB,
        search_engine: SearchEngine,
        enable_tray: bool = True,
        version_label: str = "",
    ) -> None:
        super().__init__()
        self.db = db
        self.search_engine = search_engine

        self._quitting = False
        self._shown_tray_notice = False
        self._unlock_in_progress = False
        self._manually_locked = False
        self._tray_enabled = enable_tray and QSystemTrayIcon.isSystemTrayAvailable()
        self.tray: VaultTrayController | None = None

        self.setWindowTitle("Vault Notes")
        self.resize(860, 720)
        self.setWindowIcon(make_vault_icon(self.is_db_unlocked()))

        self._build_ui()
        if version_label:
            ver_lbl = QLabel(version_label)
            ver_lbl.setTextFormat(Qt.TextFormat.PlainText)
            ver_lbl.setStyleSheet("QLabel { padding: 0 6px; color: palette(mid); }")
            self.statusBar().addPermanentWidget(ver_lbl)
            self.statusBar().setSizeGripEnabled(False)
        if self._tray_enabled:
            self.tray = VaultTrayController(
                unlocked=self.is_db_unlocked(),
                on_toggle_window=self._toggle_window_from_tray,
                on_activate_trigger=self._on_tray_trigger,
                on_unlock=self._unlock_from_tray,
                on_lock=self.lock_flow,
                on_quit=self._quit_application,
                parent=self,
            )
        self._sync_lock_state_ui()

    @property
    def tray_enabled(self) -> bool:
        return self._tray_enabled

    def is_db_unlocked(self) -> bool:
        prop = self.db.is_unlocked
        return bool(prop() if callable(prop) else prop)

    def _db_exists(self) -> bool:
        fn = self.db.exists
        return bool(fn() if callable(fn) else fn)

    def _build_ui(self) -> None:
        self.stack = QStackedWidget(self)
        self.setCentralWidget(self.stack)

        self.stack.addWidget(self._build_locked_page())
        self.stack.addWidget(self._build_workspace_page())

    def _build_locked_page(self) -> QWidget:
        locked_page = QWidget()
        locked_outer = QVBoxLayout(locked_page)
        locked_outer.addStretch(1)

        locked_card = QFrame()
        locked_card.setFrameShape(QFrame.Shape.StyledPanel)
        locked_card.setMaximumWidth(460)
        card_layout = QVBoxLayout(locked_card)
        card_layout.setContentsMargins(28, 28, 28, 28)
        card_layout.setSpacing(12)

        self.locked_icon_label = QLabel()
        self.locked_icon_label.setPixmap(make_vault_icon(False).pixmap(56, 56))
        self.locked_icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        card_layout.addWidget(self.locked_icon_label)

        locked_title = QLabel("Vault is Locked — Click Unlock to view notes and tasks")
        title_font = QFont(locked_title.font())
        title_font.setPointSize(title_font.pointSize() + 2)
        title_font.setBold(True)
        locked_title.setFont(title_font)
        locked_title.setWordWrap(True)
        locked_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        card_layout.addWidget(locked_title)

        locked_sub = QLabel(
            "Your notes, links, file references, and tasks are encrypted at rest with SQLCipher."
        )
        locked_sub.setWordWrap(True)
        locked_sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        card_layout.addWidget(locked_sub)

        self.unlock_page_btn = QPushButton("Unlock Vault")
        self.unlock_page_btn.setMinimumHeight(36)
        self.unlock_page_btn.clicked.connect(
            lambda: self.unlock_flow(parent=self, interactive=True)
        )
        card_layout.addWidget(self.unlock_page_btn)

        card_row = QHBoxLayout()
        card_row.addStretch(1)
        card_row.addWidget(locked_card)
        card_row.addStretch(1)
        locked_outer.addLayout(card_row)
        locked_outer.addStretch(1)
        return locked_page

    def _build_workspace_page(self) -> QWidget:
        workspace_page = QWidget()
        ws_layout = QVBoxLayout(workspace_page)
        ws_layout.setContentsMargins(12, 10, 12, 12)
        ws_layout.setSpacing(10)

        header_row = QHBoxLayout()
        self.status_badge = QLabel("Vault Unlocked")
        self.status_badge.setStyleSheet(
            "QLabel { border: 1px solid #14b8a6; border-radius: 4px; "
            "background-color: rgba(20, 184, 166, 0.14); padding: 4px 10px; font-weight: 600; }"
        )
        header_row.addWidget(self.status_badge)
        header_row.addStretch(1)

        self.export_btn = QPushButton("Export")
        self.export_btn.setToolTip("Export notes & tasks to Markdown or encrypted backup")
        self.export_btn.clicked.connect(self._export_vault_flow)
        header_row.addWidget(self.export_btn)

        self.lock_btn = QPushButton("Lock Vault")
        self.lock_btn.clicked.connect(self.lock_flow)
        header_row.addWidget(self.lock_btn)
        ws_layout.addLayout(header_row)

        self.workspace_tabs = QTabWidget(workspace_page)

        # Pane 1: Capture & Search
        capture_search_pane = QWidget()
        cs_layout = QVBoxLayout(capture_search_pane)
        cs_layout.setContentsMargins(6, 8, 6, 6)
        cs_layout.setSpacing(10)

        self.capture_panel = CapturePanel(
            search_engine=self.search_engine,
            is_unlocked=self.is_db_unlocked,
            parent=capture_search_pane,
        )
        self.capture_panel.entry_saved.connect(self.refresh_workspace)
        self.capture_panel.vault_locked.connect(self.lock_flow)
        cs_layout.addWidget(self.capture_panel)

        self.search_panel = SearchPanel(
            db=self.db,
            search_engine=self.search_engine,
            is_unlocked=self.is_db_unlocked,
            parent=capture_search_pane,
        )
        self.search_panel.data_changed.connect(
            lambda: QTimer.singleShot(0, self.refresh_workspace)
        )
        self.search_panel.vault_locked.connect(self.lock_flow)
        cs_layout.addWidget(self.search_panel, stretch=1)

        self.workspace_tabs.addTab(capture_search_pane, "Capture and Search")

        # Pane 2: Tasks (Overdue / Today / Upcoming / Completed)
        self.tasks_panel = TasksPanel(
            db=self.db,
            is_unlocked=self.is_db_unlocked,
            search_engine=self.search_engine,
            parent=workspace_page,
        )
        self.tasks_panel.count_changed.connect(
            lambda count: self.workspace_tabs.setTabText(1, f"Tasks ({count})")
        )
        self.tasks_panel.data_changed.connect(
            lambda: QTimer.singleShot(0, self.refresh_workspace)
        )
        self.tasks_panel.vault_locked.connect(self.lock_flow)
        self.workspace_tabs.addTab(self.tasks_panel, "Tasks (0)")
        self.workspace_tabs.setTabToolTip(1, "Tasks (Overdue / Today / Upcoming / Completed)")

        # Pane 3: Notes and others
        self.notes_panel = NotesPanel(
            db=self.db,
            is_unlocked=self.is_db_unlocked,
            search_engine=self.search_engine,
            parent=workspace_page,
        )
        self.notes_panel.data_changed.connect(
            lambda: QTimer.singleShot(0, self.refresh_workspace)
        )
        self.notes_panel.vault_locked.connect(self.lock_flow)
        self.workspace_tabs.addTab(self.notes_panel, "Notes and others")

        ws_layout.addWidget(self.workspace_tabs, stretch=1)
        return workspace_page

    def show_and_activate(self) -> None:
        self.setWindowState(
            self.windowState() & ~Qt.WindowState.WindowMinimized
            | Qt.WindowState.WindowActive
        )
        self.show()
        self.raise_()
        self.activateWindow()

    def _toggle_window_from_tray(self) -> None:
        if self.isVisible():
            self.hide()
            return
        self.show_and_activate()
        if not self.is_db_unlocked() and not self._manually_locked:
            self.unlock_flow(parent=self, interactive=True)

    def _unlock_from_tray(self) -> None:
        self.show_and_activate()
        self.unlock_flow(parent=self, interactive=True)

    def _on_tray_trigger(self) -> None:
        if self.isVisible() and self.isActiveWindow():
            self.hide()
        else:
            self.show_and_activate()
            if not self.is_db_unlocked() and not self._manually_locked:
                self.unlock_flow(parent=self, interactive=True)

    def _sync_lock_state_ui(self) -> None:
        unlocked = self.is_db_unlocked()
        icon = make_vault_icon(unlocked)
        self.setWindowIcon(icon)
        self.stack.setCurrentIndex(1 if unlocked else 0)
        if self.tray is not None:
            self.tray.update_state(unlocked, icon)

    def _export_vault_flow(self) -> None:
        if not self.is_db_unlocked():
            return
        file_path, selected_filter = QFileDialog.getSaveFileName(
            self,
            "Export Vault Notes",
            "vault-notes-export.md",
            "Markdown (*.md);;Encrypted SQLCipher Backup (*.db)",
        )
        if not file_path:
            return
        try:
            if selected_filter.startswith("Encrypted") or file_path.endswith(".db"):
                out = export_encrypted_backup(self.db, file_path)
            else:
                confirm = QMessageBox.question(
                    self,
                    "Confirm Plaintext Markdown Export",
                    "Markdown export writes your decrypted notes and tasks to disk as plaintext. Continue?",
                )
                if confirm != QMessageBox.StandardButton.Yes:
                    return
                out = export_markdown_to_file(self.db, file_path)
            QMessageBox.information(self, "Export Complete", f"Saved export to:\n{out}")
        except VaultLockedError:
            self.lock_flow()
        except Exception as exc:
            QMessageBox.warning(self, "Export Failed", str(exc))

    def handle_os_lock_request(self, reason: str) -> None:
        if self.is_db_unlocked():
            logger.info("Auto-locking vault (%s).", reason)
        self.lock_flow()

    def refresh_workspace(self) -> None:
        if not self.is_db_unlocked():
            return
        self.tasks_panel.refresh()
        self.notes_panel.refresh()

    def unlock_flow(
        self,
        parent: QWidget | None = None,
        interactive: bool = True,
    ) -> bool:
        if self.is_db_unlocked():
            self._sync_lock_state_ui()
            self.refresh_workspace()
            return True

        if self._unlock_in_progress:
            return False

        self._unlock_in_progress = True
        self._manually_locked = False
        try:
            last_error: str | None = None
            if self._db_exists():
                saved = get_saved_passphrase()
                if saved:
                    try:
                        self.db.unlock(saved)
                        logger.info("Vault unlocked via OS keyring.")
                        self._sync_lock_state_ui()
                        self.refresh_workspace()
                        self.capture_panel.focus_input()
                        return True
                    except VaultUnlockError:
                        logger.warning("Saved keyring passphrase rejected; clearing.")
                        clear_saved_passphrase()
                        last_error = (
                            "Saved keyring passphrase was rejected. "
                            "Please enter your vault passphrase."
                        )

            if not interactive:
                self._sync_lock_state_ui()
                return False

            save_pref = True
            dlg_parent = parent if parent is not None else self
            while True:
                dlg = PassphraseDialog(
                    create_mode=not self._db_exists(),
                    error_message=last_error,
                    save_checked=save_pref,
                    parent=dlg_parent,
                )
                if dlg.exec() != QDialog.DialogCode.Accepted:
                    self._sync_lock_state_ui()
                    return False

                pw, save_to_keyring = dlg.get_result()
                save_pref = save_to_keyring
                try:
                    self.db.unlock(pw)
                except VaultUnlockError as exc:
                    last_error = (
                        str(exc).strip() or "Incorrect passphrase — failed to unlock vault."
                    )
                    continue

                if save_to_keyring:
                    save_passphrase(pw)

                logger.info("Vault unlocked via passphrase dialog.")
                self._sync_lock_state_ui()
                self.refresh_workspace()
                self.capture_panel.focus_input()
                return True
        finally:
            self._unlock_in_progress = False

    def lock_flow(self) -> None:
        was_unlocked = self.is_db_unlocked()
        self._manually_locked = True
        self.capture_panel.stop_timer()
        try:
            self.search_engine.unload_models()
        except Exception:
            pass
        finally:
            try:
                self.db.lock()
            except VaultLockedError:
                pass
            except Exception:
                pass

        if was_unlocked:
            logger.info("Vault locked and UI state cleared.")
        self.capture_panel.reset_controls(clear_text=True)
        self.search_panel.clear_results()
        self.tasks_panel.clear_tasks()
        self.notes_panel.clear_notes()
        self._sync_lock_state_ui()

    def on_about_to_quit(self) -> None:
        self._quitting = True
        self.lock_flow()
        if self.tray is not None:
            self.tray.hide()

    def _quit_application(self) -> None:
        self._quitting = True
        self.lock_flow()
        if self.tray is not None:
            self.tray.hide()
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._tray_enabled and not self._quitting:
            event.ignore()
            self.hide()
            if not self._shown_tray_notice and self.tray is not None:
                self._shown_tray_notice = True
                self.tray.show_minimized_notice(self.windowIcon())
            return

        self.lock_flow()
        event.accept()
