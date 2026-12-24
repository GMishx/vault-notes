# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 Gaurav Mishra and Gemini 4 family.

"""Shared UI helpers, formatting utilities, and application icon rendering."""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
import re
from urllib.parse import quote

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QIcon, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QApplication, QPushButton, QVBoxLayout

from parser import EntryType, classify_non_task
from search import SearchHit

LOW_CONFIDENCE_THRESHOLD = 0.75
SELECTABLE_TEXT_FLAGS = (
    Qt.TextInteractionFlag.TextSelectableByMouse
    | Qt.TextInteractionFlag.TextSelectableByKeyboard
)


def entry_type_name(entry_type: EntryType | str | object) -> str:
    raw = getattr(entry_type, "value", entry_type)
    return str(raw).strip().upper() if raw is not None else "NOTE"


def non_task_type_name(text: str) -> str:
    res = classify_non_task(text)
    et = res[0] if isinstance(res, tuple) else res
    return entry_type_name(et)


def parse_iso_date(val: object) -> date | None:
    if val is None:
        return None
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, date):
        return val
    text = str(val).strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def format_timestamp(val: object) -> str:
    if val is None:
        return ""
    if isinstance(val, datetime):
        return val.strftime("%Y-%m-%d %H:%M")
    text = str(val).strip()
    if len(text) >= 16:
        return text[:16].replace("T", " ")
    return text


def extract_hit_fields(
    hit: SearchHit,
) -> tuple[int | str, str, str, str | None, str | None, float | None]:
    entry = getattr(hit, "entry", None)
    src = entry if entry is not None else hit
    entry_id = getattr(src, "id", getattr(hit, "entry_id", "?"))
    body_text = str(getattr(src, "body_text", getattr(hit, "text", "")))
    entry_type = entry_type_name(getattr(src, "entry_type", "NOTE"))
    due_raw = getattr(src, "due_date", None)
    due_str = (
        due_raw.isoformat()
        if isinstance(due_raw, date)
        else (str(due_raw) if due_raw else None)
    )
    status = getattr(src, "status", None)
    score = getattr(hit, "score", None)
    return entry_id, body_text, entry_type, due_str, status, score


def clear_layout(layout: QVBoxLayout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        widget = item.widget()
        if widget is not None:
            widget.deleteLater()


def build_copy_button(text_to_copy: str) -> QPushButton:
    copy_btn = QPushButton("Copy")
    copy_btn.setFixedWidth(64)
    copy_btn.setToolTip("Copy text to clipboard")

    def _on_copy() -> None:
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(text_to_copy)
        copy_btn.setText("Copied!")

        def _restore_label() -> None:
            try:
                copy_btn.setText("Copy")
            except RuntimeError:
                pass

        QTimer.singleShot(1000, _restore_label)

    copy_btn.clicked.connect(_on_copy)
    return copy_btn


def build_open_button(source_ref: str, entry_type: str) -> QPushButton:
    """Create an Open button that opens URLs or local paths via xdg-open/KDE."""
    open_btn = QPushButton("Open")
    open_btn.setFixedWidth(60)
    open_btn.setToolTip(f"Open {source_ref}")

    def _on_open() -> None:
        if entry_type == "FILE_REF":
            target = Path(source_ref).expanduser()
            url = QUrl.fromLocalFile(str(target))
        else:
            url = QUrl.fromUserInput(source_ref)
        QDesktopServices.openUrl(url)

    open_btn.clicked.connect(_on_open)
    return open_btn


_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_EMAIL_TASK_CUE_RE = re.compile(r"\b(?:email|e-mail|mail|follow-?up|followup)\b", re.IGNORECASE)


def extract_mailto_uri(body_text: str) -> str | None:
    """Build a mailto: URI if the text contains an email address or email/follow-up cue."""
    email_match = _EMAIL_RE.search(body_text)
    if email_match:
        addr = email_match.group(0)
    elif _EMAIL_TASK_CUE_RE.search(body_text):
        addr = ""
    else:
        return None
    subject = quote("Follow-up")
    body = quote(body_text)
    return f"mailto:{addr}?subject={subject}&body={body}"


def build_mailto_button(mailto_uri: str) -> QPushButton:
    """Create an Email button that opens a pre-populated mailto: draft."""
    btn = QPushButton("Email")
    btn.setFixedWidth(60)
    btn.setToolTip("Open pre-filled email draft (mailto:)")
    btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(mailto_uri)))
    return btn


def make_vault_icon(unlocked: bool = True) -> QIcon:
    """Return a notes/pencil theme icon, falling back to a painted notepad + pencil."""
    for theme_name in ("document-edit", "knotes", "accessories-text-editor"):
        icon = QIcon.fromTheme(theme_name)
        if not icon.isNull():
            return icon

    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    page_bg = QColor("#f8fafc")
    page_border = QColor("#0d9488") if unlocked else QColor("#64748b")
    painter.setPen(QPen(page_border, 2.8))
    painter.setBrush(page_bg)
    painter.drawRoundedRect(QRectF(10.0, 8.0, 38.0, 48.0), 6.0, 6.0)

    line_pen = QPen(QColor("#94a3b8"), 2.4)
    line_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    painter.setPen(line_pen)
    painter.drawLine(QPointF(17.0, 20.0), QPointF(40.0, 20.0))
    painter.drawLine(QPointF(17.0, 29.0), QPointF(37.0, 29.0))
    painter.drawLine(QPointF(17.0, 38.0), QPointF(33.0, 38.0))

    painter.save()
    painter.translate(42.0, 36.0)
    painter.rotate(42.0)
    painter.setPen(QPen(QColor("#b45309"), 1.6))
    painter.setBrush(QColor("#f59e0b"))
    painter.drawRoundedRect(QRectF(-4.5, -16.0, 9.0, 26.0), 1.8, 1.8)

    painter.setBrush(QColor("#fb7185"))
    painter.drawRoundedRect(QRectF(-4.5, -21.0, 9.0, 6.0), 1.8, 1.8)

    tip = QPolygonF([QPointF(-4.5, 10.0), QPointF(4.5, 10.0), QPointF(0.0, 18.0)])
    painter.setBrush(QColor("#fde68a"))
    painter.drawPolygon(tip)
    lead = QPolygonF([QPointF(-1.8, 14.8), QPointF(1.8, 14.8), QPointF(0.0, 18.0)])
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#1e293b"))
    painter.drawPolygon(lead)
    painter.restore()

    painter.end()
    return QIcon(pixmap)
