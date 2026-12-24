# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 Gaurav Mishra and Gemini 4 family.

"""Unit tests for live date extraction, confidence scoring, and entry classification."""

from __future__ import annotations

from datetime import date

from parser import classify_non_task, parse_entry

REF = date(2026, 12, 24)


def test_portal_url_with_hex_ids_is_link_not_task() -> None:
    text = (
        "Raising IP reservation request from IT portal: "
        "https://portal.example.com/item?id=sc_cat_item"
        "&sys_id=42f639e3c3e26e549d81d0fb050131f8"
        "&topic_id=0e8b47d3c38f22149d81d0fb0501311b"
    )
    res = parse_entry(text, reference_date=REF)
    assert res.due_date is None
    assert res.date_confidence == 0.0
    assert res.entry_type == "link"
    assert res.source_ref is not None
    assert "42f639e3c3e26e549d81d0fb050131f8" in res.source_ref


def test_explicit_calendar_date_is_high_confidence_task() -> None:
    text = "Send a followup email to John for IP reserve request on 4th Jan 2027."
    res = parse_entry(text, reference_date=REF)
    assert res.due_date == date(2027, 1, 4)
    assert res.date_confidence >= 0.90
    assert res.entry_type == "task"


def test_unambiguous_numeric_date_scores_high_confidence() -> None:
    text = "Run the user deactivation scripts on 25-12-2026"
    res = parse_entry(text, reference_date=REF)
    assert res.due_date == date(2026, 12, 25)
    assert res.date_confidence >= 0.95
    assert res.entry_type == "task"


def test_ambiguous_numeric_date_scores_low_confidence() -> None:
    text = "Review quarterly report on 04-05-2026"
    res = parse_entry(text, reference_date=REF)
    assert res.due_date == date(2026, 5, 4)
    assert res.date_confidence < 0.75
    assert res.entry_type == "task"


def test_relative_dates_and_vague_period_confidence() -> None:
    tomorrow = parse_entry("Perform backup tomorrow", reference_date=REF)
    assert tomorrow.due_date == date(2026, 12, 25)
    assert tomorrow.date_confidence >= 0.85
    assert tomorrow.entry_type == "task"

    next_week = parse_entry("Check logs next week", reference_date=REF)
    assert next_week.due_date == date(2026, 12, 31)
    assert next_week.date_confidence < 0.75
    assert next_week.entry_type == "task"


def test_file_ref_and_ipv4_do_not_produce_false_dates() -> None:
    file_res = parse_entry("See specs at /home/alice/2026-01-02/design.md", reference_date=REF)
    assert file_res.due_date is None
    assert file_res.entry_type == "file_ref"
    assert file_res.source_ref == "/home/alice/2026-01-02/design.md"

    ip_res = parse_entry("Server IP is 10.12.24.26", reference_date=REF)
    assert ip_res.due_date is None
    assert ip_res.entry_type == "note"


def test_classify_non_task_markdown_link() -> None:
    kind, ref = classify_non_task("Portal [link](https://example.org/a/b) details")
    assert kind == "link"
    assert ref == "https://example.org/a/b"
