# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 Gaurav Mishra and Gemini 4 family.

"""OS sleep/screen-lock D-Bus monitor and Déjà Dup UNIX-socket backup hook."""

from __future__ import annotations

import logging
import os
from pathlib import Path
import socket
import threading

from PySide6.QtCore import QObject, Signal

logger = logging.getLogger(__name__)


def get_control_socket_path() -> Path:
    runtime_dir = os.environ.get("XDG_RUNTIME_DIR")
    if runtime_dir:
        return Path(runtime_dir) / "vault-notes.sock"
    return Path(f"/tmp/vault-notes-{os.getuid()}.sock")


def send_lock_for_backup(timeout: float = 3.0) -> bool:
    """Ask a running vault-notes instance to checkpoint and lock via UNIX socket."""
    sock_path = get_control_socket_path()
    if not sock_path.exists():
        logger.info("No running vault-notes instance found at %s.", sock_path)
        return True

    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(timeout)
            client.connect(str(sock_path))
            client.sendall(b"LOCK\n")
            reply = client.recv(64).decode("utf-8", errors="ignore").strip()
            logger.info("Backup lock hook reply: %s", reply)
            return reply == "OK"
    except OSError as exc:
        logger.warning("Could not reach running vault-notes socket (%s): %s", sock_path, exc)
        return False


class OSLifecycleMonitor(QObject):
    """Watches D-Bus sleep/lock signals and a local UNIX socket for backup lock."""

    lock_requested = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._stop_event = threading.Event()
        self._threads: list[threading.Thread] = []
        self._sock_path = get_control_socket_path()
        self._server_sock: socket.socket | None = None

    def start(self) -> None:
        self._start_socket_listener()
        self._start_dbus_watcher("system")
        self._start_dbus_watcher("session")

    def stop(self) -> None:
        self._stop_event.set()
        if self._server_sock is not None:
            try:
                self._server_sock.close()
            except OSError:
                pass
            self._server_sock = None
        try:
            if self._sock_path.exists():
                self._sock_path.unlink()
        except OSError:
            pass

    def _start_socket_listener(self) -> None:
        try:
            if self._sock_path.exists():
                self._sock_path.unlink()
            srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            srv.bind(str(self._sock_path))
            os.chmod(self._sock_path, 0o600)
            srv.listen(4)
            srv.settimeout(0.5)
            self._server_sock = srv
        except OSError as exc:
            logger.warning("Control socket unavailable: %s", exc)
            return

        def _serve() -> None:
            while not self._stop_event.is_set() and self._server_sock is not None:
                try:
                    conn, _ = self._server_sock.accept()
                except TimeoutError:
                    continue
                except OSError:
                    break
                with conn:
                    try:
                        cmd = conn.recv(64).decode("utf-8", errors="ignore").strip().upper()
                        if cmd == "LOCK":
                            self.lock_requested.emit("pre-backup hook")
                            conn.sendall(b"OK\n")
                        else:
                            conn.sendall(b"ERR\n")
                    except OSError:
                        pass

        t = threading.Thread(target=_serve, name="vault-notes-sock", daemon=True)
        t.start()
        self._threads.append(t)

    def _start_dbus_watcher(self, bus_kind: str) -> None:
        def _watch() -> None:
            try:
                from jeepney import MatchRule, message_bus
                from jeepney.io.blocking import open_dbus_connection
            except Exception as exc:
                logger.warning("jeepney D-Bus watcher (%s) unavailable: %s", bus_kind, exc)
                return

            try:
                conn = open_dbus_connection(bus=bus_kind.upper())
            except Exception as exc:
                logger.warning("Cannot connect to %s D-Bus: %s", bus_kind, exc)
                return

            try:
                if bus_kind == "system":
                    rules = [
                        MatchRule(
                            type="signal",
                            interface="org.freedesktop.login1.Manager",
                            member="PrepareForSleep",
                            path="/org/freedesktop/login1",
                        )
                    ]
                else:
                    rules = [
                        MatchRule(
                            type="signal",
                            interface="org.freedesktop.ScreenSaver",
                            member="ActiveChanged",
                        ),
                        MatchRule(
                            type="signal",
                            interface="org.kde.screensaver",
                            member="AboutToLock",
                        ),
                    ]
                for rule in rules:
                    conn.send_and_get_reply(message_bus.AddMatch(rule))
                logger.info("Listening for %s D-Bus auto-lock signals.", bus_kind)

                while not self._stop_event.is_set():
                    try:
                        msg = conn.receive(timeout=1.0)
                    except TimeoutError:
                        continue
                    member = msg.header.fields.get(3)  # HeaderFields.member == 3
                    if member == "AboutToLock" or (msg.body and bool(msg.body[0])):
                        reason = "system suspend" if bus_kind == "system" else "screen lock"
                        self.lock_requested.emit(reason)
            except Exception as exc:
                if not self._stop_event.is_set():
                    logger.warning("D-Bus %s watcher stopped: %s", bus_kind, exc)
            finally:
                try:
                    conn.close()
                except Exception:
                    pass

        t = threading.Thread(target=_watch, name=f"vault-notes-dbus-{bus_kind}", daemon=True)
        t.start()
        self._threads.append(t)
