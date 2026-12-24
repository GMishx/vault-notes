# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 Gaurav Mishra and Gemini 4 family.

"""CLI entrypoint for vault-notes (PySide6 desktop & KDE Plasma system tray UI)."""

from __future__ import annotations

import argparse
import logging
from pathlib import Path
import subprocess
import sys

APP_DIR = Path(__file__).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from db import VaultDB
from lifecycle import OSLifecycleMonitor, send_lock_for_backup
from notifications import run_due_notification_check
from search import SearchEngine
from ui.main_window import MainWindow

__version__ = "2.0.0"


def _configure_logging() -> None:
    """Configure STDOUT-only logging (no log files)."""
    root = logging.getLogger()
    if root.handlers:
        return
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(
        logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s", "%H:%M:%S")
    )
    root.addHandler(handler)
    root.setLevel(logging.INFO)


def _get_git_short_sha() -> str:
    """Return the first 5 characters of the current git commit SHA, or 'unknown'."""
    try:
        out = subprocess.check_output(
            ["git", "-C", str(APP_DIR), "rev-parse", "--short=5", "HEAD"],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=2,
        )
        sha = out.strip()
        return sha[:5] if sha else "unknown"
    except Exception:
        return "unknown"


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
    parser.add_argument(
        "--lock-for-backup",
        action="store_true",
        help="Checkpoint and lock any running Vault Notes instance (for Déjà Dup), then exit.",
    )
    parser.add_argument(
        "--notify-due",
        action="store_true",
        help="Check overdue/today tasks via OS keyring, send a KDE notification, and exit.",
    )
    parser.add_argument(
        "--install-desktop",
        action="store_true",
        help="Install KDE application menu entry (~/.local/share/applications/vault-notes.desktop).",
    )
    parser.add_argument(
        "--autostart",
        action="store_true",
        help="Used with --install-desktop to also enable KDE login autostart (--start-hidden).",
    )
    return parser


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    return _build_arg_parser().parse_args(argv)


def _install_desktop_entries(autostart: bool = False) -> None:
    """Install user-local .desktop launcher (and optional KDE autostart)."""
    launcher = APP_DIR / "vault-notes.sh"
    apps_dir = Path.home() / ".local" / "share" / "applications"
    apps_dir.mkdir(parents=True, exist_ok=True)
    desktop_body = (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=Vault Notes\n"
        "Comment=Offline encrypted personal memory & task vault\n"
        f"Exec={launcher}\n"
        f"Path={APP_DIR}\n"
        "Icon=document-edit\n"
        "Terminal=false\n"
        "Categories=Office;Utility;\n"
    )
    (apps_dir / "vault-notes.desktop").write_text(desktop_body, encoding="utf-8")

    local_bin = Path.home() / ".local" / "bin"
    local_bin.mkdir(parents=True, exist_ok=True)
    bin_link = local_bin / "vault-notes"
    if bin_link.is_symlink() or bin_link.exists():
        bin_link.unlink()
    bin_link.symlink_to(launcher)

    if autostart:
        auto_dir = Path.home() / ".config" / "autostart"
        auto_dir.mkdir(parents=True, exist_ok=True)
        auto_body = desktop_body.replace(
            f"Exec={launcher}\n",
            f"Exec={launcher} --start-hidden\n",
        )
        (auto_dir / "vault-notes.desktop").write_text(auto_body, encoding="utf-8")

    print(f"Installed launcher: {apps_dir / 'vault-notes.desktop'}")
    print(f"Installed CLI link: {bin_link}")
    if autostart:
        print(f"Installed autostart: {Path.home() / '.config' / 'autostart' / 'vault-notes.desktop'}")


def main(argv: list[str] | None = None) -> int:
    if str(APP_DIR) not in sys.path:
        sys.path.insert(0, str(APP_DIR))

    _configure_logging()
    logger = logging.getLogger("vault-notes")

    raw_argv = sys.argv[1:] if argv is None else list(argv)
    args, remaining = _build_arg_parser().parse_known_args(raw_argv)

    if args.install_desktop:
        _install_desktop_entries(autostart=args.autostart)
        return 0

    if args.lock_for_backup:
        return 0 if send_lock_for_backup() else 1

    if args.notify_due:
        db = _create_vault_db(args.db_path)
        return run_due_notification_check(db)

    qt_args = [sys.argv[0], *remaining]

    app = QApplication(qt_args)
    app.setApplicationName("Vault Notes")
    app.setApplicationVersion(__version__)
    app.setOrganizationName("vault-notes")

    git_sha = _get_git_short_sha()
    logger.info("Starting Vault Notes v%s (%s)", __version__, git_sha)

    db = _create_vault_db(args.db_path)
    search_engine = SearchEngine(db)

    window = MainWindow(
        db=db,
        search_engine=search_engine,
        enable_tray=not args.no_tray,
        version_label=f"v{__version__} ({git_sha})",
    )
    lifecycle_monitor = OSLifecycleMonitor(parent=window)
    lifecycle_monitor.lock_requested.connect(window.handle_os_lock_request)
    lifecycle_monitor.start()

    app.setQuitOnLastWindowClosed(not window.tray_enabled)
    app.aboutToQuit.connect(lifecycle_monitor.stop)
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
