# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 Gaurav Mishra and Gemini 4 family.

"""Modal dialogs for creating or unlocking the vault-notes SQLCipher vault."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QVBoxLayout,
    QWidget,
)

from ui.helpers import make_vault_icon


class PassphraseDialog(QDialog):
    """Modal dialog for creating or unlocking the SQLCipher encrypted vault."""

    def __init__(
        self,
        create_mode: bool = False,
        error_message: str | None = None,
        save_checked: bool = True,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._create_mode = create_mode
        self.setWindowTitle(
            "Create Encrypted Vault Notes" if create_mode else "Unlock Vault Notes"
        )
        self.setWindowIcon(make_vault_icon(False))
        self.setModal(True)
        self.setMinimumWidth(420)

        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        subtitle = QLabel(
            "Initialize your local SQLCipher vault with a strong passphrase."
            if create_mode
            else "Enter your SQLCipher vault passphrase to unlock notes and tasks."
        )
        subtitle.setWordWrap(True)
        layout.addWidget(subtitle)

        self.error_banner = QLabel()
        self.error_banner.setWordWrap(True)
        self.error_banner.setTextFormat(Qt.TextFormat.PlainText)
        self.error_banner.setStyleSheet(
            "QLabel { border: 1px solid #ef4444; border-radius: 4px; "
            "background-color: rgba(239, 68, 68, 0.14); padding: 6px 8px; }"
        )
        if error_message:
            self.error_banner.setText(error_message)
            self.error_banner.show()
        else:
            self.error_banner.hide()
        layout.addWidget(self.error_banner)

        form = QFormLayout()
        form.setSpacing(8)

        self.passphrase_edit = QLineEdit()
        self.passphrase_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.passphrase_edit.setPlaceholderText("Vault passphrase")
        form.addRow("Passphrase:", self.passphrase_edit)

        self.confirm_edit: QLineEdit | None = None
        if create_mode:
            self.confirm_edit = QLineEdit()
            self.confirm_edit.setEchoMode(QLineEdit.EchoMode.Password)
            self.confirm_edit.setPlaceholderText("Confirm vault passphrase")
            form.addRow("Confirm Passphrase:", self.confirm_edit)

        layout.addLayout(form)

        self.save_checkbox = QCheckBox(
            "Save passphrase in system keyring (Seahorse / KDE Wallet)"
        )
        self.save_checkbox.setChecked(save_checked)
        layout.addWidget(self.save_checkbox)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        ok_btn = buttons.button(QDialogButtonBox.StandardButton.Ok)
        if ok_btn is not None:
            ok_btn.setText("Create Vault" if create_mode else "Unlock")
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.passphrase_edit.setFocus()

    def _show_error(self, message: str) -> None:
        self.error_banner.setText(message)
        self.error_banner.show()

    def _on_accept(self) -> None:
        pw = self.passphrase_edit.text()
        if not pw:
            self._show_error("Passphrase cannot be empty.")
            self.passphrase_edit.setFocus()
            return

        if self._create_mode and self.confirm_edit is not None:
            if pw != self.confirm_edit.text():
                self._show_error("Passphrases do not match.")
                self.confirm_edit.setFocus()
                self.confirm_edit.selectAll()
                return

        self.accept()

    def get_result(self) -> tuple[str, bool]:
        return self.passphrase_edit.text(), self.save_checkbox.isChecked()
