# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 Gaurav Mishra and Gemini 4 family.

"""KDE Plasma / freedesktop system tray controller for vault-notes."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QObject
from PySide6.QtGui import QAction, QIcon
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from ui.helpers import make_vault_icon


class VaultTrayController(QObject):
    """Encapsulates the system tray icon and context menu actions."""

    def __init__(
        self,
        unlocked: bool,
        on_toggle_window: Callable[[], None],
        on_activate_trigger: Callable[[], None],
        on_unlock: Callable[[], None],
        on_lock: Callable[[], None],
        on_quit: Callable[[], None],
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._on_activate_trigger = on_activate_trigger

        self.tray_icon = QSystemTrayIcon(make_vault_icon(unlocked), self)
        self.tray_icon.setToolTip("Vault Notes — Locked")

        menu = QMenu()
        self.action_show_hide = QAction("Show / Hide Window", self)
        self.action_show_hide.triggered.connect(on_toggle_window)
        menu.addAction(self.action_show_hide)

        menu.addSeparator()

        self.action_unlock = QAction("Unlock Vault", self)
        self.action_unlock.triggered.connect(on_unlock)
        menu.addAction(self.action_unlock)

        self.action_lock = QAction("Lock Vault", self)
        self.action_lock.triggered.connect(on_lock)
        menu.addAction(self.action_lock)

        menu.addSeparator()

        self.action_quit = QAction("Quit", self)
        self.action_quit.triggered.connect(on_quit)
        menu.addAction(self.action_quit)

        self.tray_menu = menu
        self.tray_icon.setContextMenu(menu)
        self.tray_icon.activated.connect(self._on_activated)
        self.tray_icon.show()
        self.update_state(unlocked, make_vault_icon(unlocked))

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self._on_activate_trigger()

    def update_state(self, unlocked: bool, icon: QIcon) -> None:
        self.tray_icon.setIcon(icon)
        self.tray_icon.setToolTip(
            "Vault Notes — Unlocked" if unlocked else "Vault Notes — Locked"
        )
        self.action_unlock.setVisible(not unlocked)
        self.action_unlock.setEnabled(not unlocked)
        self.action_lock.setVisible(unlocked)
        self.action_lock.setEnabled(unlocked)

    def show_minimized_notice(self, icon: QIcon) -> None:
        self.tray_icon.showMessage(
            "Vault Notes",
            "Minimized to system tray. Choose Quit from the tray menu to exit.",
            icon,
            2500,
        )

    def hide(self) -> None:
        self.tray_icon.hide()
