# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 Gaurav Mishra and Gemini 4 family.

"""CLI entrypoint for vault-notes (PySide6 desktop & KDE Plasma system tray UI)."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

APP_DIR = Path(__file__).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from db import VaultDB
from search import SearchEngine
from ui.main_window import MainWindow

__version__ = "1.0.0"


def _create_vault_db(db_path: Path | None = None) -> VaultDB:
    if db_path is not None:
        return VaultDB(db_path)
    return VaultDB(APP_DIR / "data" / "vault.db")


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Vault Notes desktop & tray UI")
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    parser.add_argument(
        "--no-tray",
        action="store_true",
        help="Disable KDE/freedesktop system tray integration and quit on window close.",
    )
    parser.add_argument(
        "--start-hidden",
        action="store_true",
        help="Start minimized in the system tray when tray is available.",
    )
    parser.add_argument(
        "--db-path",
        type=Path,
        default=None,
        help="Optional custom path to the SQLCipher database file.",
    )
    return parser


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    return _build_arg_parser().parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    if str(APP_DIR) not in sys.path:
        sys.path.insert(0, str(APP_DIR))

    raw_argv = sys.argv[1:] if argv is None else list(argv)
    args, remaining = _build_arg_parser().parse_known_args(raw_argv)
    qt_args = [sys.argv[0], *remaining]

    app = QApplication(qt_args)
    app.setApplicationName("Vault Notes")
    app.setApplicationVersion(__version__)
    app.setOrganizationName("vault-notes")

    db = _create_vault_db(args.db_path)
    search_engine = SearchEngine(db)

    window = MainWindow(
        db=db,
        search_engine=search_engine,
        enable_tray=not args.no_tray,
    )
    app.setQuitOnLastWindowClosed(not window.tray_enabled)
    app.aboutToQuit.connect(window.on_about_to_quit)

    # Attempt non-interactive keyring unlock before showing UI
    window.unlock_flow(parent=window, interactive=False)

    if not (args.start_hidden and window.tray_enabled):
        window.show()
        if not window.is_db_unlocked():
            QTimer.singleShot(
                0, lambda: window.unlock_flow(parent=window, interactive=True)
            )

    return app.exec()


if __name__ == "__main__":
    if str(APP_DIR) not in sys.path:
        sys.path.insert(0, str(APP_DIR))
    sys.exit(main())
