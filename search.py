# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 Gaurav Mishra and Gemini 4 family.

"""Hybrid retrieval engine & query intent router for the vault-notes vault.

Routes natural-language queries to:
1. ``sql_task`` — exact SQL task/schedule queries (zero hallucination, <2ms)
2. ``hybrid``   — Porter-stemmed SQLite FTS5 + lazy ONNX ``bge-small-en-v1.5``
                  dense cosine similarity fused via Reciprocal Rank Fusion (RRF)
3. ``slm_stub`` — documented Phase 2 hook for optional local GGUF SLM synthesis

``fastembed`` is imported lazily on first embedding request, runs strictly offline
once cached on disk, automatically unloads after idle timeout to reclaim RAM, and
degrades gracefully to FTS5 + SQL if offline before initial model download.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
import gc
import logging
from pathlib import Path
import re
import threading
import time
from typing import TYPE_CHECKING, Any, Literal

import numpy as np

if __package__:
    from .db import EntryRecord, TaskQueryMode, VaultDB
    from .parser import parse_entry
    from .slm import LocalSLM
else:
    from db import EntryRecord, TaskQueryMode, VaultDB
    from parser import parse_entry
    from slm import LocalSLM

if TYPE_CHECKING:
    from fastembed import TextEmbedding

logger = logging.getLogger(__name__)

HitSource = Literal["sql_task", "hybrid", "fts_only"]
RouteKind = Literal["sql_task", "hybrid", "slm", "slm_stub"]

_TOKEN_RE = re.compile(r"[A-Za-z0-9]+")

_FTS_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "the",
        "for",
        "to",
        "of",
        "in",
        "on",
        "at",
        "by",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "my",
        "me",
        "i",
        "do",
        "does",
        "did",
        "have",
        "has",
        "had",
        "any",
        "what",
        "which",
        "with",
        "from",
        "about",
        "and",
        "or",
        "not",
        "show",
        "list",
        "find",
        "get",
    }
)

_STANDALONE_TASK_QUERIES = frozenset(
    {
        "today",
        "overdue",
        "upcoming",
        "pending",
        "todo",
        "todos",
        "task",
        "tasks",
        "open task",
        "open tasks",
        "all tasks",
        "my tasks",
        "my todos",
        "pending tasks",
        "pending todos",
        "agenda",
        "checklist",
    }
)

_TASK_NOUN_RE = re.compile(
    r"\b(?:tasks?|todos?|due|overdue|pending|upcoming|agenda|checklist|follow-?ups?)\b",
    re.IGNORECASE,
)
_OVERDUE_RE = re.compile(r"\boverdue\b", re.IGNORECASE)
_UPCOMING_RE = re.compile(r"\b(?:upcoming|future|later)\b", re.IGNORECASE)
_TODAY_CUE_RE = re.compile(r"\btoday\b", re.IGNORECASE)
_TODAY_STRICT_RE = re.compile(r"\b(?:only\s+today|today\s+only|strictly\s+today)\b", re.IGNORECASE)

# Schedule / list cues that distinguish task-list queries from topic searches
# (so e.g. "IP reserve followup" stays in hybrid search while
# "Do I have any task for today?" or "pending todos" routes to sql_task).
_SCHEDULE_QUESTION_CUE_RE = re.compile(
    r"(?:"
    r"\bdo\s+i\s+have\b"
    r"|\bwhat\s+do\s+i\s+have\b"
    r"|\bwhat(?:'s|\s+is|\s+are)?\s+(?:my\s+|the\s+)?(?:open\s+|pending\s+)?(?:tasks?|todos?|due|agenda|checklist)\b"
    r"|\bany\s+(?:open\s+|pending\s+)?(?:tasks?|todos?)\b"
    r"|\b(?:show|list|view|all|open|my|pending)\s+(?:me\s+)?(?:all\s+|my\s+|open\s+|pending\s+)?(?:tasks?|todos?|agenda|checklist)\b"
    r"|\b(?:tasks?|todos?|agenda|due)\s+(?:for|on|by|before|until|today|tomorrow|this|next)\b"
    r"|\bdue\s+(?:today|tomorrow|this|next|soon)\b"
    r")",
    re.IGNORECASE,
)

_COSINE_SIM_THRESHOLD = 0.42
_RRF_K = 60.0
_RRF_WEIGHT_FTS = 1.0
_RRF_WEIGHT_VEC = 1.0
_LOW_CONFIDENCE_SLM_THRESHOLD = 0.45
_RETRY_COOLDOWN_SECONDS = 60.0


@dataclass
class SearchHit:
    entry: EntryRecord
    score: float
    source: HitSource


@dataclass
class SearchResponse:
    query: str
    route: RouteKind
    route_reason: str
    hits: list[SearchHit]
    synthesis: str | None = None


_SYNTHESIS_CUE_RE = re.compile(
    r"^\s*(?:summarize|summarise|explain|overview|what\s+did\s+i\s+(?:note|write|save)|how\s+do\s+i)\b",
    re.IGNORECASE,
)


class SearchEngine:
    MODEL_NAME = "BAAI/bge-small-en-v1.5"

    def __init__(
        self,
        db: VaultDB,
        model_cache_dir: Path | str | None = None,
        idle_unload_seconds: float = 180.0,
    ) -> None:
        self._db = db
        default_cache = db.db_path.parent / "models"
        self._model_cache_dir: Path = (
            Path(model_cache_dir) if model_cache_dir is not None else default_cache
        )
        self._idle_unload_seconds = float(idle_unload_seconds)
        self._embedder: TextEmbedding | Any | None = None
        self._unload_timer: threading.Timer | None = None
        self._unavailable_until: float = 0.0
        self._model_lock = threading.RLock()
        self._slm = LocalSLM(
            model_dir=self._model_cache_dir,
            idle_unload_seconds=self._idle_unload_seconds,
        )

    def _reset_idle_timer(self) -> None:
        """Restart the daemon idle timer so ONNX weights unload after inactivity."""
        if self._unload_timer is not None:
            self._unload_timer.cancel()
            self._unload_timer = None
        if self._embedder is not None and self._idle_unload_seconds > 0:
            timer = threading.Timer(self._idle_unload_seconds, self.unload_models)
            timer.daemon = True
            timer.start()
            self._unload_timer = timer

    def _has_cached_model_files(self) -> bool:
        if not self._model_cache_dir.is_dir():
            return False
        try:
            for item in self._model_cache_dir.rglob("*"):
                if item.is_file() and item.suffix.lower() in {".onnx", ".json"}:
                    return True
            return any(self._model_cache_dir.iterdir())
        except OSError:
            return False

    def _get_embedder(self) -> Any | None:
        """Lazily load fastembed ONNX model, preferring strictly offline local cache."""
        with self._model_lock:
            if self._embedder is not None:
                self._reset_idle_timer()
                return self._embedder

            if time.monotonic() < self._unavailable_until:
                return None

            try:
                from fastembed import TextEmbedding
            except Exception as exc:
                logger.warning("fastembed unavailable; falling back to FTS5+SQL: %s", exc)
                self._unavailable_until = time.monotonic() + _RETRY_COOLDOWN_SECONDS
                return None

            try:
                self._model_cache_dir.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                logger.warning("Cannot create model cache dir %s: %s", self._model_cache_dir, exc)

            embedder: Any | None = None
            if self._has_cached_model_files():
                try:
                    embedder = TextEmbedding(
                        model_name=self.MODEL_NAME,
                        cache_dir=str(self._model_cache_dir),
                        local_files_only=True,
                    )
                except Exception as local_exc:
                    logger.debug(
                        "Cached local_files_only load failed (%s); attempting standard load.",
                        local_exc,
                    )

            if embedder is None:
                try:
                    embedder = TextEmbedding(
                        model_name=self.MODEL_NAME,
                        cache_dir=str(self._model_cache_dir),
                    )
                except Exception as exc:
                    logger.warning(
                        "Embedding model %s unavailable offline; continuing with FTS5+SQL: %s",
                        self.MODEL_NAME,
                        exc,
                    )
                    self._unavailable_until = time.monotonic() + _RETRY_COOLDOWN_SECONDS
                    return None

            self._embedder = embedder
            self._reset_idle_timer()
            return self._embedder

    @staticmethod
    def _normalize_vector(raw_vec: Any) -> bytes:
        arr = np.asarray(raw_vec, dtype=np.float32).reshape(-1)
        norm = float(np.linalg.norm(arr))
        if norm > 0.0:
            arr = arr / norm
        return arr.astype(np.float32, copy=False).tobytes()

    def embed_text(self, text: str) -> bytes | None:
        if not text or not text.strip():
            return None

        with self._model_lock:
            embedder = self._get_embedder()
            if embedder is None:
                return None
            try:
                raw_vec = next(iter(embedder.embed([text])))
                vec_bytes = self._normalize_vector(raw_vec)
                self._reset_idle_timer()
                return vec_bytes
            except Exception as exc:
                logger.warning("Failed to compute embedding: %s", exc)
                return None

    def ingest_entry(
        self,
        body_text: str,
        due_date: str | None = None,
        date_confidence: float = 1.0,
    ) -> EntryRecord:
        vec_bytes = self.embed_text(body_text)
        model_name = self.MODEL_NAME if vec_bytes is not None else None
        return self._db.add_entry(
            body_text=body_text,
            due_date=due_date,
            date_confidence=date_confidence,
            embedding=vec_bytes,
            embedding_model=model_name,
        )

    def update_entry(
        self,
        entry_id: int,
        body_text: str,
        due_date: str | None = None,
        date_confidence: float = 1.0,
    ) -> EntryRecord:
        updated = self._db.update_entry(
            entry_id=entry_id,
            body_text=body_text,
            due_date=due_date,
            date_confidence=date_confidence,
        )
        vec_bytes = self.embed_text(body_text)
        if vec_bytes is not None:
            self._db.upsert_embedding(updated.id, vec_bytes, self.MODEL_NAME)
        return updated

    def backfill_missing_embeddings(self) -> int:
        missing = self._db.get_entries_missing_embeddings(self.MODEL_NAME)
        if not missing:
            return 0

        with self._model_lock:
            embedder = self._get_embedder()
            if embedder is None:
                return 0
            try:
                texts = [entry.body_text for entry in missing]
                vectors = list(embedder.embed(texts))
            except Exception as exc:
                logger.warning("Embedding backfill failed: %s", exc)
                return 0

            count = 0
            for entry, raw_vec in zip(missing, vectors):
                vec_bytes = self._normalize_vector(raw_vec)
                self._db.upsert_embedding(entry.id, vec_bytes, self.MODEL_NAME)
                count += 1

            self._reset_idle_timer()
            return count

    def unload_models(self) -> None:
        with self._model_lock:
            if self._unload_timer is not None:
                self._unload_timer.cancel()
                self._unload_timer = None
            had_model = self._embedder is not None
            self._embedder = None
        if had_model:
            gc.collect()
        self._slm.unload()

    @staticmethod
    def _classify_sql_task_intent(
        query: str,
        ref_date: date,
    ) -> tuple[TaskQueryMode, str | None, str] | None:
        """Detect schedule/task-list queries and map them to an exact SQL mode."""
        cleaned = " ".join(query.strip().lower().rstrip("?!.").split())
        if not cleaned:
            return None

        is_standalone = cleaned in _STANDALONE_TASK_QUERIES
        has_overdue = bool(_OVERDUE_RE.search(cleaned))
        has_upcoming = bool(_UPCOMING_RE.search(cleaned))
        has_today = bool(_TODAY_CUE_RE.search(cleaned))
        has_task_noun = bool(_TASK_NOUN_RE.search(cleaned))
        has_schedule_cue = bool(_SCHEDULE_QUESTION_CUE_RE.search(cleaned))
        parsed = parse_entry(query, reference_date=ref_date)

        # Require an explicit schedule/list cue, standalone task command,
        # overdue/upcoming keyword, or a task word paired with a parsed date.
        is_task_intent = (
            is_standalone
            or has_overdue
            or has_upcoming
            or has_schedule_cue
            or (has_task_noun and parsed.due_date is not None)
        )
        if not is_task_intent:
            return None

        if has_overdue and not has_today:
            return ("overdue_only", None, "Open overdue tasks (< reference date)")

        if has_upcoming and parsed.due_date is None:
            return ("upcoming", None, "Upcoming open tasks (> reference date)")

        if has_today or (parsed.due_date is not None and parsed.due_date == ref_date):
            if _TODAY_STRICT_RE.search(cleaned):
                return ("today_only", None, f"Open tasks due strictly on {ref_date.isoformat()}")
            return (
                "today_or_overdue",
                None,
                f"Open tasks due on or before {ref_date.isoformat()}",
            )

        if parsed.due_date is not None:
            target_iso = parsed.due_date.isoformat()
            return (
                "on_or_before",
                target_iso,
                f"Open tasks due on or before {target_iso}",
            )

        return ("all_open", None, "All open tasks ordered by due date")

    @staticmethod
    def _build_fts_query(query: str) -> str:
        """Build a safe Porter-stemmed FTS5 OR query from meaningful alphanumeric tokens."""
        raw_tokens = [tok.lower() for tok in _TOKEN_RE.findall(query)]
        if not raw_tokens:
            return ""

        filtered = [tok for tok in raw_tokens if tok not in _FTS_STOPWORDS]
        active_tokens = filtered if filtered else raw_tokens

        # Deduplicate preserving order; quote each token so FTS5 operators
        # ("and", "or", "not", "near") are treated as stemmed terms safely.
        unique_tokens = list(dict.fromkeys(active_tokens))
        return " OR ".join(f'"{tok}"' for tok in unique_tokens)

    def _route_slm(
        self,
        query: str,
        context_hits: list[SearchHit],
        reason: str = "Local GGUF SLM synthesis grounded strictly on retrieved entries",
        on_token: Callable[[str], None] | None = None,
    ) -> SearchResponse | None:
        """Route 3: On-demand local GGUF SLM synthesis grounded on retrieved hits."""
        answer = (
            self._slm.synthesize(query, context_hits, on_token=on_token)
            if on_token is not None
            else self._slm.synthesize(query, context_hits)
        )
        if not answer:
            return None
        return SearchResponse(
            query=query,
            route="slm",
            route_reason=reason,
            hits=context_hits,
            synthesis=answer,
        )

    def search(
        self,
        query: str,
        ref_date: date | None = None,
        limit: int = 15,
        use_slm: bool = False,
        on_token: Callable[[str], None] | None = None,
    ) -> SearchResponse:
        effective_ref = ref_date or date.today()
        if not query or not query.strip():
            return SearchResponse(
                query=query,
                route="hybrid",
                route_reason="Empty query",
                hits=[],
            )

        # Route 1: Deterministic SQL task/schedule query
        task_intent = self._classify_sql_task_intent(query, effective_ref)
        if task_intent is not None:
            mode, target_iso, reason = task_intent
            records = self._db.query_tasks_sql(
                mode=mode,
                ref_date=effective_ref.isoformat(),
                target_date=target_iso,
            )
            hits = [
                SearchHit(
                    entry=rec,
                    score=round(1.0 / (1.0 + idx * 0.05), 6),
                    source="sql_task",
                )
                for idx, rec in enumerate(records[: max(1, int(limit))])
            ]
            return SearchResponse(
                query=query,
                route="sql_task",
                route_reason=reason,
                hits=hits,
            )

        # Route 2: Hybrid lexical (FTS5 Porter BM25) + dense semantic (ONNX cosine) + RRF
        self.backfill_missing_embeddings()

        candidate_pool = max(int(limit) * 3, 30)
        fts_query = self._build_fts_query(query)
        fts_results = (
            self._db.search_fts(fts_query, limit=candidate_pool) if fts_query else []
        )

        fts_ranks: dict[int, int] = {}
        entry_map: dict[int, EntryRecord] = {}
        for rank_idx, (entry, _bm25_score) in enumerate(fts_results, start=1):
            fts_ranks[entry.id] = rank_idx
            entry_map[entry.id] = entry

        vec_ranks: dict[int, int] = {}
        q_bytes = self.embed_text(query)
        vec_available = q_bytes is not None

        if q_bytes is not None:
            q_vec = np.frombuffer(q_bytes, dtype=np.float32)
            expected_nbytes = q_vec.nbytes
            stored = self._db.load_all_embeddings()
            valid_ids: list[int] = []
            valid_vecs: list[np.ndarray] = []
            for entry_id, blob in stored:
                if len(blob) == expected_nbytes:
                    valid_ids.append(entry_id)
                    valid_vecs.append(np.frombuffer(blob, dtype=np.float32))

            if valid_vecs:
                mat = np.vstack(valid_vecs)
                sims = mat @ q_vec
                passing_indices = np.where(sims >= _COSINE_SIM_THRESHOLD)[0]
                if passing_indices.size > 0:
                    sorted_order = passing_indices[np.argsort(-sims[passing_indices])]
                    for rank_idx, arr_idx in enumerate(
                        sorted_order[:candidate_pool], start=1
                    ):
                        vec_ranks[valid_ids[int(arr_idx)]] = rank_idx

        all_candidate_ids = set(fts_ranks) | set(vec_ranks)
        missing_ids = [eid for eid in all_candidate_ids if eid not in entry_map]
        if missing_ids:
            entry_map.update(self._db.get_entries_by_ids(missing_ids))

        hit_source: HitSource = "hybrid" if vec_available else "fts_only"
        max_rrf = (
            (_RRF_WEIGHT_FTS + _RRF_WEIGHT_VEC) / (_RRF_K + 1.0)
            if vec_available
            else _RRF_WEIGHT_FTS / (_RRF_K + 1.0)
        )
        fused: list[SearchHit] = []
        for eid in all_candidate_ids:
            entry_obj = entry_map.get(eid)
            if entry_obj is None:
                continue
            if entry_obj.entry_type == "task" and entry_obj.status == "done":
                continue
            rrf_score = 0.0
            if eid in fts_ranks:
                rrf_score += _RRF_WEIGHT_FTS / (_RRF_K + fts_ranks[eid])
            if eid in vec_ranks:
                rrf_score += _RRF_WEIGHT_VEC / (_RRF_K + vec_ranks[eid])
            norm_score = min(1.0, rrf_score / max_rrf) if max_rrf > 0.0 else 0.0
            fused.append(
                SearchHit(
                    entry=entry_obj,
                    score=round(norm_score, 4),
                    source=hit_source,
                )
            )

        fused.sort(key=lambda h: (h.score, h.entry.id), reverse=True)
        top_hits = fused[: max(1, int(limit))]

        top_score = top_hits[0].score if top_hits else 0.0
        low_confidence_fallback = top_score < _LOW_CONFIDENCE_SLM_THRESHOLD
        wants_slm = use_slm or (
            self._slm.is_available()
            and (bool(_SYNTHESIS_CUE_RE.search(query)) or low_confidence_fallback)
        )
        if wants_slm:
            slm_context = top_hits
            if not slm_context:
                recent = self._db.list_recent_entries(limit=6, include_tasks=True)
                slm_context = [
                    SearchHit(entry=rec, score=0.0, source="fts_only")
                    for rec in recent
                    if not (rec.entry_type == "task" and rec.status == "done")
                ]
            if slm_context:
                slm_reason = (
                    "Low-confidence search match — routed to local GGUF SLM fallback"
                    if (low_confidence_fallback and not use_slm and not _SYNTHESIS_CUE_RE.search(query))
                    else "Local GGUF SLM synthesis grounded strictly on retrieved entries"
                )
                slm_resp = self._route_slm(
                    query,
                    slm_context,
                    reason=slm_reason,
                    on_token=on_token,
                )
                if slm_resp is not None:
                    return slm_resp

        reason = (
            "Hybrid FTS5 (Porter BM25) + ONNX cosine RRF"
            if vec_available
            else "FTS5 (Porter BM25) lexical search (embeddings offline/unavailable)"
        )
        if use_slm and top_hits:
            reason += " (SLM unavailable: add a .gguf model in data/models/ + llama-cpp-python)"
        return SearchResponse(
            query=query,
            route="hybrid",
            route_reason=reason,
            hits=top_hits,
        )
