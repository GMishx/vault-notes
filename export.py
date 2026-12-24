# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 Gaurav Mishra and Gemini 4 family.

"""Export utilities for Markdown and checkpointed encrypted vault backups."""

from __future__ import annotations

from datetime import date
import os
from pathlib import Path
import shutil

from db import EntryRecord, VaultDB


def format_vault_markdown(db: VaultDB, ref_date: date | None = None) -> str:
    """Render open tasks, completed tasks, and notes/links/file refs as Markdown."""
    today = ref_date or date.today()
    all_entries = db.list_recent_entries(limit=10000, include_tasks=True)

    open_tasks = [e for e in all_entries if e.entry_type == "task" and e.status != "done"]
    done_tasks = [e for e in all_entries if e.entry_type == "task" and e.status == "done"]
    other_entries = [e for e in all_entries if e.entry_type != "task"]

    open_tasks.sort(key=lambda e: (e.due_date or "9999-12-31", e.id))

    lines: list[str] = [
        "# Vault Notes Export",
        "",
        f"_Exported on {today.isoformat()}_",
        "",
        f"## Open Tasks ({len(open_tasks)})",
        "",
    ]
    if open_tasks:
        for t in open_tasks:
            due = t.due_date or "no-date"
            lines.append(f"- [ ] `[{due}]` {t.body_text}")
    else:
        lines.append("_None_")

    lines.extend(["", f"## Completed Tasks ({len(done_tasks)})", ""])
    if done_tasks:
        for t in done_tasks:
            due = t.due_date or "no-date"
            lines.append(f"- [x] `[{due}]` {t.body_text}")
    else:
        lines.append("_None_")

    lines.extend(["", f"## Notes, Links & File References ({len(other_entries)})", ""])
    if other_entries:
        for item in other_entries:
            lines.append(
                f"- **[{item.entry_type.upper()}]** ({item.created_at[:10]}) {item.body_text}"
            )
    else:
        lines.append("_None_")

    lines.append("")
    return "\n".join(lines)


def export_markdown_to_file(db: VaultDB, dest_path: Path | str) -> Path:
    target = Path(dest_path)
    content = format_vault_markdown(db)
    target.write_text(content, encoding="utf-8")
    return target


def export_encrypted_backup(db: VaultDB, dest_path: Path | str) -> Path:
    """Checkpoint SQLCipher WAL and copy the encrypted vault file safely."""
    target = Path(dest_path)
    db.checkpoint()
    shutil.copy2(db.db_path, target)
    try:
        os.chmod(target, 0o600)
    except OSError:
        pass
    return target
