# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 Gaurav Mishra and Gemini 4 family.

"""Opt-in KDE Plasma desktop notification helper (org.freedesktop.Notifications)."""

from __future__ import annotations

from datetime import date
import logging
import shutil
import subprocess

from db import VaultDB, VaultUnlockError
from keyring_auth import get_saved_passphrase

logger = logging.getLogger(__name__)


def send_desktop_notification(title: str, body: str) -> bool:
    """Send a desktop notification via D-Bus or notify-send fallback."""
    try:
        from jeepney import DBusAddress, new_method_call
        from jeepney.io.blocking import open_dbus_connection

        conn = open_dbus_connection(bus="SESSION")
        try:
            addr = DBusAddress(
                "/org/freedesktop/Notifications",
                bus_name="org.freedesktop.Notifications",
                interface="org.freedesktop.Notifications",
            )
            msg = new_method_call(
                addr,
                "Notify",
                "susssasa{sv}i",
                ("Vault Notes", 0, "document-edit", title, body, [], {}, 6000),
            )
            conn.send_and_get_reply(msg)
            return True
        finally:
            conn.close()
    except Exception as exc:
        logger.debug("D-Bus Notify failed (%s); trying notify-send.", exc)

    notify_bin = shutil.which("notify-send")
    if notify_bin:
        try:
            subprocess.run(
                [notify_bin, "-a", "Vault Notes", "-i", "document-edit", title, body],
                check=False,
                timeout=5,
            )
            return True
        except Exception as exc:
            logger.warning("notify-send failed: %s", exc)
    return False


def run_due_notification_check(db: VaultDB) -> int:
    """Unlock via OS keyring if available, notify on due/overdue tasks, and lock."""
    if not db.exists():
        logger.info("Vault does not exist yet; skipping notification check.")
        return 0

    passphrase = get_saved_passphrase()
    if not passphrase:
        logger.info("OS keyring passphrase unavailable/locked; skipping notification check.")
        return 0

    try:
        db.unlock(passphrase)
    except VaultUnlockError as exc:
        logger.warning("Could not unlock vault for notification check: %s", exc)
        return 1

    try:
        today = date.today()
        today_iso = today.isoformat()
        due_tasks = db.query_tasks_sql("today_or_overdue", today_iso)
        if not due_tasks:
            logger.info("No overdue or due-today tasks.")
            return 0

        overdue_count = sum(1 for t in due_tasks if t.due_date and t.due_date < today_iso)
        today_count = len(due_tasks) - overdue_count
        parts: list[str] = []
        if overdue_count:
            parts.append(f"{overdue_count} overdue")
        if today_count:
            parts.append(f"{today_count} due today")

        summary = ", ".join(parts)
        preview = "\n".join(f"• {t.body_text[:90]}" for t in due_tasks[:3])
        send_desktop_notification(
            f"Vault Notes: {summary}",
            preview,
        )
        logger.info("Sent KDE due-task notification (%s).", summary)
        return 0
    finally:
        db.lock()
