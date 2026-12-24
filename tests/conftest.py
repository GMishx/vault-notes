# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 Gaurav Mishra and Gemini 4 family.

"""Pytest configuration and offline fixtures for vault-notes."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import sys

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

APP_DIR = Path(__file__).resolve().parent.parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))


@pytest.fixture(scope="session")
def qapp():
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance()
    if app is None:
        app = QApplication(["vault-notes-test"])
    return app


@pytest.fixture
def vault_db(tmp_path: Path):
    from db import VaultDB

    db = VaultDB(tmp_path / "vault.db")
    db.unlock("test-passphrase-123")
    try:
        yield db
    finally:
        db.lock()


def _deterministic_embed(text: str, dims: int = 32) -> bytes:
    """Offline bag-of-trigrams deterministic unit vector for fast tests."""
    vec = np.zeros(dims, dtype=np.float32)
    clean = text.lower()
    for i in range(max(1, len(clean) - 2)):
        gram = clean[i : i + 3].encode("utf-8")
        idx = int.from_bytes(hashlib.blake2b(gram, digest_size=2).digest(), "little") % dims
        vec[idx] += 1.0
    norm = float(np.linalg.norm(vec))
    if norm > 0:
        vec /= norm
    return vec.tobytes()


@pytest.fixture
def search_engine(vault_db, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from search import SearchEngine

    engine = SearchEngine(
        vault_db,
        model_cache_dir=tmp_path / "models",
        idle_unload_seconds=5.0,
    )
    monkeypatch.setattr(engine, "embed_text", _deterministic_embed)
    monkeypatch.setattr(engine, "backfill_missing_embeddings", lambda: 0)
    return engine
