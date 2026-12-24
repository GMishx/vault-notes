# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 Gaurav Mishra and Gemini 4 family.

"""Tests for v3 features: export utilities, mailto: extraction, and SLM Route 3."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from db import EntryRecord
from export import export_encrypted_backup, export_markdown_to_file, format_vault_markdown
from search import SearchHit
from slm import LocalSLM
from ui.helpers import extract_mailto_uri


def test_extract_mailto_uri_explicit_email_and_followup_cue() -> None:
    uri1 = extract_mailto_uri("Send followup email to alice@example.com about IP reserve")
    assert uri1 is not None
    assert uri1.startswith("mailto:alice@example.com?subject=Follow-up&body=")

    uri2 = extract_mailto_uri("Send a followup email to John for IP reserve request.")
    assert uri2 is not None
    assert uri2.startswith("mailto:?subject=Follow-up&body=")

    assert extract_mailto_uri("Buy groceries tomorrow") is None


def test_export_markdown_and_encrypted_backup(vault_db, tmp_path: Path) -> None:
    vault_db.add_entry("Portal link: https://example.org/docs", due_date=None)
    vault_db.add_entry("Finish audit", due_date="2027-02-01", date_confidence=0.95)

    md = format_vault_markdown(vault_db, ref_date=date(2026, 12, 24))
    assert "# Vault Notes Export" in md
    assert "Finish audit" in md
    assert "https://example.org/docs" in md

    md_path = export_markdown_to_file(vault_db, tmp_path / "out.md")
    assert md_path.is_file()
    assert "Finish audit" in md_path.read_text(encoding="utf-8")

    bak_path = export_encrypted_backup(vault_db, tmp_path / "backup.db")
    assert bak_path.is_file()
    assert bak_path.stat().st_size > 0


def test_slm_grounded_prompt_and_route3_search(
    search_engine,
    tmp_path: Path,
    monkeypatch,
) -> None:
    rec = search_engine.ingest_entry("Reserve IP via https://portal.example.com/ip")
    hit = SearchHit(entry=rec, score=1.0, source="hybrid")
    prompt = LocalSLM.build_grounded_prompt("How do I reserve IP?", [hit])
    assert f"[#{rec.id} | link]" in prompt
    assert "https://portal.example.com/ip" in prompt

    monkeypatch.setattr(
        search_engine._slm,
        "synthesize",
        lambda q, hits: f"Use the portal link in [#{hits[0].entry.id}].",
    )
    resp = search_engine.search("How do I reserve IP?", use_slm=True)
    assert resp.route == "slm"
    assert resp.synthesis == f"Use the portal link in [#{rec.id}]."
    assert resp.hits[0].entry.body_text == rec.body_text


def test_low_confidence_search_routes_to_slm_automatically(
    search_engine,
    monkeypatch,
) -> None:
    import numpy as np

    rec = search_engine.ingest_entry("Wifi guest passcode is winter-mint-42")
    monkeypatch.setattr(
        search_engine,
        "embed_text",
        lambda _t: np.zeros(32, dtype=np.float32).tobytes(),
    )
    monkeypatch.setattr(search_engine._slm, "is_available", lambda: True)
    monkeypatch.setattr(
        search_engine._slm,
        "synthesize",
        lambda q, hits: f"Guest wifi code is in [#{hits[0].entry.id}].",
    )

    # Query has zero lexical overlap and low vector similarity -> automatic Route 3 fallback
    resp = search_engine.search("wireless network credentials")
    assert resp.route == "slm"
    assert "Low-confidence" in resp.route_reason
    assert resp.synthesis == f"Guest wifi code is in [#{rec.id}]."
    assert any(h.entry.id == rec.id for h in resp.hits)


def test_gpu_detection_and_env_override(monkeypatch) -> None:
    import installer
    from slm import detect_gpu_layers

    monkeypatch.setenv("VAULT_NOTES_SLM_GPU_LAYERS", "12")
    assert detect_gpu_layers() == 12
    monkeypatch.delenv("VAULT_NOTES_SLM_GPU_LAYERS", raising=False)

    class _FakeLlamaModule:
        @staticmethod
        def llama_supports_gpu_offload() -> bool:
            return True

    assert detect_gpu_layers(_FakeLlamaModule()) == -1

    monkeypatch.setattr(installer.shutil, "which", lambda _name: "/usr/bin/nvidia-smi")
    for cuda_ver, expected in (("13.2", "cu132"), ("12.5", "cu125"), ("12.4", "cu124"), ("11.8", "cu118")):
        monkeypatch.setattr(
            installer.subprocess,
            "check_output",
            lambda *a, cv=cuda_ver, **kw: f"CUDA Version: {cv}",
        )
        assert installer.detect_accelerator() == expected

    monkeypatch.setattr(installer.shutil, "which", lambda _name: None)
    assert installer.detect_accelerator() == "cpu"


def test_slm_streaming_token_callback(tmp_path: Path, monkeypatch) -> None:
    slm = LocalSLM(tmp_path)
    rec = EntryRecord(
        id=1,
        body_text="VPN portal is https://vpn.example.org",
        entry_type="link",
        source_ref="https://vpn.example.org",
        created_at="2026-12-24T00:00:00+00:00",
        updated_at="2026-12-24T00:00:00+00:00",
    )
    hit = SearchHit(entry=rec, score=1.0, source="hybrid")

    class _FakeLLM:
        def create_chat_completion(self, **kwargs):
            assert kwargs.get("stream") is True
            return iter(
                [
                    {"choices": [{"delta": {"content": "Use "}}]},
                    {"choices": [{"delta": {"content": "https://vpn.example.org."}}]},
                ]
            )

    monkeypatch.setattr(slm, "_get_llm", lambda: _FakeLLM())
    tokens: list[str] = []
    out = slm.synthesize("Where is VPN?", [hit], on_token=tokens.append)
    assert tokens == ["Use ", "https://vpn.example.org."]
    assert out == "Use https://vpn.example.org."
