# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 Gaurav Mishra and Gemini 4 family.

"""Deterministic fast entry classifier and natural-language due-date parser.

Enforces the core domain invariant:
    entry_type == "task"  <=>  due_date is not None

Sanitizes URLs, Markdown links, filesystem paths, and IPv4 addresses prior to
scanning for date candidates so hex query IDs, version paths, and IP octets
never trigger false-positive due dates.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from functools import lru_cache
import re
import threading
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from dateparser.date import DateDataParser

EntryType = Literal["note", "link", "file_ref", "task"]
NonTaskEntryType = Literal["note", "link", "file_ref"]

# --- URL & File Reference Extraction Patterns ---

_MD_HTTP_LINK_RE = re.compile(
    r"\[([^\]]*)\]\((https?://(?:[^\s()<>]+|\([^\s()<>]*\))+)\)",
    re.IGNORECASE,
)
_BARE_HTTP_URL_RE = re.compile(r"https?://[^\s<>)\]]+", re.IGNORECASE)

_MD_FILE_LINK_RE = re.compile(
    r"\[([^\]]*)\]\(((?:file://|~/|\./|/(?:home|etc|var|opt|tmp|mnt|media|usr)/)[^\s()<>]+)\)",
    re.IGNORECASE,
)
_FILE_REF_RE = re.compile(
    r"(?:^|(?<=[\s(\[\"'`]))"
    r"((?:file://(?:~/|/)|~/|\./|/(?:home|etc|var|opt|tmp|mnt|media|usr)/)[^\s<>)\]\'\"`]+)"
)

# --- Sanitization Patterns (applied before date scanning) ---

_SAN_MD_LINK_RE = re.compile(
    r"\[([^\]]*)\]\((?:https?|file)://(?:[^\s()<>]+|\([^\s()<>]*\))+\)",
    re.IGNORECASE,
)
_SAN_URL_RE = re.compile(r"(?:https?|file)://\S+", re.IGNORECASE)
_SAN_FILEPATH_RE = re.compile(
    r"(?:^|(?<=[\s(\[\"'`]))(?:~/|\./|/[A-Za-z0-9._-]+/)\S+"
)
_SAN_IPV4_RE = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}(?:/\d{1,2})?\b")

# --- Date Candidate Patterns ---

_MONTH_PAT = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|"
    r"nov(?:ember)?|dec(?:ember)?)"
)
_WEEKDAY_PAT = (
    r"(?:mon(?:day)?|tue(?:s(?:day)?)?|wed(?:nesday)?|"
    r"thu(?:r(?:s(?:day)?)?)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?)"
)

_WEEKDAY_MAP: dict[str, int] = {
    "mon": 0,
    "monday": 0,
    "tue": 1,
    "tues": 1,
    "tuesday": 1,
    "wed": 2,
    "wednesday": 2,
    "thu": 3,
    "thur": 3,
    "thurs": 3,
    "thursday": 3,
    "fri": 4,
    "friday": 4,
    "sat": 5,
    "saturday": 5,
    "sun": 6,
    "sunday": 6,
}

_MONTH_MAP: dict[str, int] = {
    "jan": 1,
    "january": 1,
    "feb": 2,
    "february": 2,
    "mar": 3,
    "march": 3,
    "apr": 4,
    "april": 4,
    "may": 5,
    "jun": 6,
    "june": 6,
    "jul": 7,
    "july": 7,
    "aug": 8,
    "august": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "oct": 10,
    "october": 10,
    "nov": 11,
    "november": 11,
    "dec": 12,
    "december": 12,
}

# High-confidence (0.90 - 0.98)
_ISO_DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
_DMY_YEAR_RE = re.compile(
    rf"\b(\d{{1,2}}(?:st|nd|rd|th)?\s+(?:of\s+)?{_MONTH_PAT}\.?\s*,?\s*\d{{4}})\b",
    re.IGNORECASE,
)
_MDY_YEAR_RE = re.compile(
    rf"\b({_MONTH_PAT}\.?\s+\d{{1,2}}(?:st|nd|rd|th)?\s*,?\s*\d{{4}})\b",
    re.IGNORECASE,
)
_REL_EXACT_RE = re.compile(
    r"\b(day\s+after\s+tomorrow|today|tomorrow)\b",
    re.IGNORECASE,
)
_REL_IN_OFFSET_RE = re.compile(
    r"\b(in\s+(\d+)\s+(day|days|week|weeks|month|months))\b",
    re.IGNORECASE,
)
_NEXT_WEEKDAY_RE = re.compile(
    rf"\b(next\s+({_WEEKDAY_PAT}))\b",
    re.IGNORECASE,
)

# Medium / Low-confidence (0.50 - 0.72; triggers UI review highlight when < 0.75)
_EOD_RE = re.compile(r"\b(eod|end\s+of\s+day)\b", re.IGNORECASE)
_DMY_NO_YEAR_RE = re.compile(
    rf"\b((?:(?:on|by)\s+)?(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?({_MONTH_PAT})\.?)\b(?!\s*,?\s*\d{{4}})",
    re.IGNORECASE,
)
_MDY_NO_YEAR_RE = re.compile(
    rf"\b((?:(?:on|by)\s+)?({_MONTH_PAT})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?)\b(?!\s*,?\s*\d{{4}})",
    re.IGNORECASE,
)
_PREP_WEEKDAY_RE = re.compile(
    rf"\b((on|by|this)\s+({_WEEKDAY_PAT}))\b",
    re.IGNORECASE,
)
_NUMERIC_DATE_RE = re.compile(
    r"(?<![vV\d.])\b(\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|\d{1,2}\.\d{1,2}\.\d{4})\b(?![.\d])"
)
_NEXT_PERIOD_RE = re.compile(r"\b(next\s+(week|month))\b", re.IGNORECASE)
_EOW_RE = re.compile(r"\b(eow|end\s+of\s+week)\b", re.IGNORECASE)

_TRAILING_PUNCT = ".,;:!?'\""
_DDP_LOCK = threading.Lock()


@dataclass(frozen=True)
class ParseResult:
    due_date: date | None
    date_confidence: float        # 0.0..1.0 (0.0 when due_date is None)
    matched_span: str | None      # matched date phrase if due_date found, else None
    entry_type: EntryType         # 'task' iff due_date is not None; else 'link' | 'file_ref' | 'note'
    source_ref: str | None        # first URL or local file path extracted from raw text, if any


@lru_cache(maxsize=8)
def _build_ddp_for_ref(ref: date) -> DateDataParser | None:
    """Lazily initialize DateDataParser cached per reference date."""
    try:
        from dateparser.date import DateDataParser

        return DateDataParser(
            languages=["en"],
            settings={
                "RELATIVE_BASE": datetime.combine(ref, time.min),
                "PREFER_DATES_FROM": "future",
                "RETURN_AS_TIMEZONE_AWARE": False,
                "DATE_ORDER": "DMY",
            },
        )
    except Exception:
        return None


def _parse_with_dateparser(phrase: str, ref: date) -> date | None:
    """Parse a short candidate date phrase using the cached DateDataParser."""
    with _DDP_LOCK:
        ddp = _build_ddp_for_ref(ref)
        if ddp is None:
            return None
        try:
            data = ddp.get_date_data(phrase)
        except Exception:
            return None
    dt = getattr(data, "date_obj", None)
    if isinstance(dt, datetime):
        return dt.date()
    if isinstance(dt, date):
        return dt
    return None


def _clean_extracted_url(url: str) -> str:
    cleaned = url.strip().rstrip(_TRAILING_PUNCT)
    # Strip unmatched closing parens/brackets at the end of bare URLs.
    while cleaned.endswith(")") and cleaned.count(")") > cleaned.count("("):
        cleaned = cleaned[:-1].rstrip(_TRAILING_PUNCT)
    while cleaned.endswith("]") and cleaned.count("]") > cleaned.count("["):
        cleaned = cleaned[:-1].rstrip(_TRAILING_PUNCT)
    return cleaned


def _clean_extracted_path(raw_path: str) -> str:
    cleaned = raw_path.strip().rstrip(_TRAILING_PUNCT)
    if cleaned.lower().startswith("file://"):
        cleaned = cleaned[7:]
    return cleaned


def classify_non_task(text: str) -> tuple[NonTaskEntryType, str | None]:
    """Classify raw text ignoring due dates, returning (non_task_type, source_ref).

    Checks HTTP(S) URLs first (Markdown links and bare URLs, picking whichever
    appears earliest in the text), then local filesystem path references, and
    defaults to ("note", None).
    """
    if not text:
        return ("note", None)

    md_http = _MD_HTTP_LINK_RE.search(text)
    bare_http = _BARE_HTTP_URL_RE.search(text)

    if md_http and bare_http:
        # If the bare match starts inside the Markdown link, prefer the clean Markdown target.
        if md_http.start() <= bare_http.start():
            return ("link", _clean_extracted_url(md_http.group(2)))
        return ("link", _clean_extracted_url(bare_http.group(0)))
    if md_http:
        return ("link", _clean_extracted_url(md_http.group(2)))
    if bare_http:
        return ("link", _clean_extracted_url(bare_http.group(0)))

    md_file = _MD_FILE_LINK_RE.search(text)
    bare_file = _FILE_REF_RE.search(text)
    if md_file and bare_file:
        if md_file.start() <= bare_file.start():
            return ("file_ref", _clean_extracted_path(md_file.group(2)))
        return ("file_ref", _clean_extracted_path(bare_file.group(1)))
    if md_file:
        return ("file_ref", _clean_extracted_path(md_file.group(2)))
    if bare_file:
        return ("file_ref", _clean_extracted_path(bare_file.group(1)))

    return ("note", None)


def _sanitize_for_date_scan(text: str) -> str:
    """Strip URLs, file paths, and IPv4 addresses while preserving Markdown labels."""
    sanitized = _SAN_MD_LINK_RE.sub(r"\1", text)
    sanitized = _SAN_URL_RE.sub(" ", sanitized)
    sanitized = _SAN_FILEPATH_RE.sub(" ", sanitized)
    sanitized = _SAN_IPV4_RE.sub(" ", sanitized)
    return sanitized


def _add_months(base: date, months: int) -> date:
    total_month = (base.month - 1) + months
    year = base.year + total_month // 12
    month = (total_month % 12) + 1
    # Clamp day to valid end-of-month
    for day in (base.day, 30, 29, 28):
        try:
            return date(year, month, day)
        except ValueError:
            continue
    return date(year, month, 28)


def _infer_future_month_day(month: int, day: int, ref: date) -> date | None:
    """Resolve a month/day without explicit year to the next valid occurrence >= ref."""
    for year in (ref.year, ref.year + 1, ref.year + 2, ref.year + 4):
        try:
            candidate = date(year, month, day)
        except ValueError:
            continue
        if candidate >= ref:
            return candidate
    return None


def _parse_numeric_date_candidate(
    span: str,
    ref: date,
) -> tuple[date | None, float]:
    """Parse DD-MM-YYYY / DD/MM/YYYY / DD.MM.YYYY and score ambiguity accurately.

    When day > 12, month > 12, or day == month with a 4-digit year (e.g. 25-12-2026),
    there is zero DD/MM vs MM/DD ambiguity so confidence is 0.95. Ambiguous pairs
    where both parts are in 1..12 (e.g. 04-05-2026) receive 0.58.
    """
    parts = re.split(r"[/.-]", span)
    if len(parts) != 3:
        return (None, 0.0)

    try:
        p1, p2, y_raw = int(parts[0]), int(parts[1]), int(parts[2])
    except ValueError:
        return (None, 0.0)

    has_4digit_year = len(parts[2]) == 4
    y_val = y_raw + 2000 if y_raw < 100 else y_raw

    parsed: date | None = None
    # Prefer DMY order first (e.g. 25-12-2026 -> 2026-12-25), fall back to MDY if p2 > 12.
    try:
        parsed = date(y_val, p2, p1)
    except ValueError:
        try:
            parsed = date(y_val, p1, p2)
        except ValueError:
            parsed = _parse_with_dateparser(span, ref)

    if parsed is None:
        return (None, 0.0)

    unambiguous_order = (p1 > 12) or (p2 > 12) or (p1 == p2)
    if unambiguous_order and has_4digit_year:
        return (parsed, 0.95)
    if unambiguous_order:
        return (parsed, 0.82)
    return (parsed, 0.58)


def _extract_due_date(sanitized: str, ref: date) -> tuple[date | None, float, str | None]:
    """Scan sanitized text for date candidates ordered from highest to lowest confidence."""
    # 1. Explicit ISO YYYY-MM-DD (0.98)
    for m in _ISO_DATE_RE.finditer(sanitized):
        span = m.group(1)
        try:
            return (date.fromisoformat(span), 0.98, span)
        except ValueError:
            continue

    # 2. Explicit Day + Month Name + 4-digit Year / Month Name + Day + 4-digit Year (0.95)
    for pattern in (_DMY_YEAR_RE, _MDY_YEAR_RE):
        for m in pattern.finditer(sanitized):
            span = m.group(1)
            parsed = _parse_with_dateparser(span, ref)
            if parsed is None:
                # Deterministic fallback if dateparser is unavailable
                clean = re.sub(r"(\d{1,2})(?:st|nd|rd|th)\b", r"\1", span, flags=re.IGNORECASE)
                clean = re.sub(r"\bof\b", " ", clean, flags=re.IGNORECASE)
                clean = re.sub(r"[,.]", " ", clean)
                tokens = clean.split()
                if len(tokens) == 3:
                    try:
                        if tokens[0].isdigit():
                            d_val, m_val, y_val = int(tokens[0]), _MONTH_MAP[tokens[1].lower()], int(tokens[2])
                        else:
                            m_val, d_val, y_val = _MONTH_MAP[tokens[0].lower()], int(tokens[1]), int(tokens[2])
                        parsed = date(y_val, m_val, d_val)
                    except (KeyError, ValueError):
                        parsed = None
            if parsed is not None:
                return (parsed, 0.95, span)

    # 2b. Unambiguous numeric dates (e.g. 25-12-2026 where day > 12 -> 0.95 / 0.82)
    ambiguous_numeric_match: tuple[date, float, str] | None = None
    for m in _NUMERIC_DATE_RE.finditer(sanitized):
        span = m.group(1)
        parsed_num, conf_num = _parse_numeric_date_candidate(span, ref)
        if parsed_num is not None:
            if conf_num >= 0.80:
                return (parsed_num, conf_num, span)
            if ambiguous_numeric_match is None:
                ambiguous_numeric_match = (parsed_num, conf_num, span)

    # 3. Clear relative phrases (0.90)
    m = _REL_EXACT_RE.search(sanitized)
    if m:
        span = m.group(1)
        norm = " ".join(span.lower().split())
        if norm == "today":
            return (ref, 0.90, span)
        if norm == "tomorrow":
            return (ref + timedelta(days=1), 0.90, span)
        if norm == "day after tomorrow":
            return (ref + timedelta(days=2), 0.90, span)

    m = _REL_IN_OFFSET_RE.search(sanitized)
    if m:
        span = m.group(1)
        amount = int(m.group(2))
        unit = m.group(3).lower()
        parsed = _parse_with_dateparser(span, ref)
        if parsed is None:
            if unit.startswith("day"):
                parsed = ref + timedelta(days=amount)
            elif unit.startswith("week"):
                parsed = ref + timedelta(weeks=amount)
            elif unit.startswith("month"):
                parsed = _add_months(ref, amount)
        return (parsed, 0.90, span)

    m = _NEXT_WEEKDAY_RE.search(sanitized)
    if m:
        span = m.group(1)
        wd_key = m.group(2).lower()
        target_wd = _WEEKDAY_MAP[wd_key]
        days_ahead = (target_wd - ref.weekday()) % 7
        if days_ahead == 0:
            days_ahead = 7
        return (ref + timedelta(days=days_ahead), 0.90, span)

    # 4. EOD / End of Day (0.70)
    m = _EOD_RE.search(sanitized)
    if m:
        return (ref, 0.70, m.group(1))

    # 5. Day + Month Name WITHOUT year (0.68 — year inferred)
    for m in _DMY_NO_YEAR_RE.finditer(sanitized):
        span = m.group(1)
        day_val = int(m.group(2))
        month_str = m.group(3).lower()
        # Guard against lowercase modal verb "may" preceded only by bare number without preposition/ordinal
        if month_str == "may" and m.group(3) == "may" and not re.search(
            r"(?:on|by|st|nd|rd|th|of)", span, re.IGNORECASE
        ):
            continue
        core_phrase = re.sub(r"^(?:on|by)\s+", "", span, flags=re.IGNORECASE)
        parsed = _parse_with_dateparser(core_phrase, ref)
        if parsed is None and month_str in _MONTH_MAP:
            parsed = _infer_future_month_day(_MONTH_MAP[month_str], day_val, ref)
        if parsed is not None:
            return (parsed, 0.68, span)

    for m in _MDY_NO_YEAR_RE.finditer(sanitized):
        span = m.group(1)
        month_str = m.group(2).lower()
        day_val = int(m.group(3))
        if month_str == "may" and m.group(2) == "may" and not re.search(
            r"(?:on|by|st|nd|rd|th)", span, re.IGNORECASE
        ):
            continue
        core_phrase = re.sub(r"^(?:on|by)\s+", "", span, flags=re.IGNORECASE)
        parsed = _parse_with_dateparser(core_phrase, ref)
        if parsed is None and month_str in _MONTH_MAP:
            parsed = _infer_future_month_day(_MONTH_MAP[month_str], day_val, ref)
        if parsed is not None:
            return (parsed, 0.68, span)

    # 6. Preposition + Weekday without "next" (0.65)
    m = _PREP_WEEKDAY_RE.search(sanitized)
    if m:
        span = m.group(1)
        wd_str = m.group(3).lower()
        parsed = _parse_with_dateparser(wd_str, ref)
        if parsed is None or parsed < ref:
            target_wd = _WEEKDAY_MAP[wd_str]
            days_ahead = (target_wd - ref.weekday()) % 7
            parsed = ref + timedelta(days=days_ahead)
        return (parsed, 0.65, span)

    # 7. Ambiguous numeric slash/dash/dot dates (0.58 — both day & month in 1..12)
    if ambiguous_numeric_match is not None:
        return ambiguous_numeric_match

    # 8. Vague relative periods: next week / next month / eow / end of week (0.55)
    m = _NEXT_PERIOD_RE.search(sanitized)
    if m:
        span = m.group(1)
        unit = m.group(2).lower()
        if unit == "week":
            return (ref + timedelta(days=7), 0.55, span)
        return (_add_months(ref, 1), 0.55, span)

    m = _EOW_RE.search(sanitized)
    if m:
        span = m.group(1)
        days_until_friday = (4 - ref.weekday()) % 7
        return (ref + timedelta(days=days_until_friday), 0.55, span)

    return (None, 0.0, None)


def parse_entry(text: str, reference_date: date | None = None) -> ParseResult:
    """Parse raw capture text into a classified ParseResult with due-date confidence."""
    if not text or not text.strip():
        return ParseResult(
            due_date=None,
            date_confidence=0.0,
            matched_span=None,
            entry_type="note",
            source_ref=None,
        )

    ref = reference_date or date.today()
    non_task_type, source_ref = classify_non_task(text)
    sanitized = _sanitize_for_date_scan(text)
    due_date, confidence, matched_span = _extract_due_date(sanitized, ref)

    if due_date is not None:
        clamped_conf = max(0.0, min(1.0, float(confidence)))
        return ParseResult(
            due_date=due_date,
            date_confidence=clamped_conf,
            matched_span=matched_span,
            entry_type="task",
            source_ref=source_ref,
        )

    return ParseResult(
        due_date=None,
        date_confidence=0.0,
        matched_span=None,
        entry_type=non_task_type,
        source_ref=source_ref,
    )
