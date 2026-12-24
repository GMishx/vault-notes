# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 Gaurav Mishra and Gemini 4 family.

"""On-demand local quantized GGUF Small Language Model (Route 3) helper.

Strictly lazy-loaded only when synthesis is requested, grounded solely on
retrieved EntryRecord rows, and automatically unloaded after an idle timeout.
"""

from __future__ import annotations

from collections.abc import Callable
import ctypes
import gc
import logging
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from search import SearchHit

logger = logging.getLogger(__name__)


def _preload_cuda_libs() -> None:
    """Preload pip-installed NVIDIA CUDA runtime libs so libllama.so finds libcudart.so.12."""
    for base in sys.path:
        nvidia_dir = Path(base) / "nvidia"
        if not nvidia_dir.is_dir():
            continue
        for lib_name in ("libcudart.so.12", "libcublasLt.so.12", "libcublas.so.12"):
            for candidate in nvidia_dir.glob(f"*/lib/{lib_name}"):
                try:
                    ctypes.CDLL(str(candidate), mode=ctypes.RTLD_GLOBAL)
                except OSError:
                    pass


def detect_gpu_layers(llama_module: Any | None = None) -> int:
    """Choose n_gpu_layers: env override, else -1 when GPU offload is available, else 0."""
    override = os.environ.get("VAULT_NOTES_SLM_GPU_LAYERS")
    if override is not None:
        try:
            return int(override)
        except ValueError:
            pass

    if llama_module is not None:
        supports_gpu = getattr(llama_module, "llama_supports_gpu_offload", None)
        if callable(supports_gpu):
            try:
                return -1 if supports_gpu() else 0
            except Exception:
                pass

    if shutil.which("nvidia-smi"):
        try:
            res = subprocess.run(
                ["nvidia-smi"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=2,
                check=False,
            )
            if res.returncode == 0:
                return -1
        except Exception:
            pass
    return 0


class LocalSLM:
    """Optional llama-cpp-python wrapper for grounded synthesis (Route 3)."""

    def __init__(
        self,
        model_dir: Path | str,
        model_path: Path | str | None = None,
        idle_unload_seconds: float = 180.0,
    ) -> None:
        self._model_dir = Path(model_dir)
        self._explicit_model_path = Path(model_path) if model_path else None
        self._idle_unload_seconds = float(idle_unload_seconds)
        self._llm: Any | None = None
        self._unload_timer: threading.Timer | None = None
        self._lock = threading.RLock()

    def resolve_model_path(self) -> Path | None:
        env_path = os.environ.get("VAULT_NOTES_SLM_PATH")
        if env_path:
            p = Path(env_path).expanduser()
            if p.is_file():
                return p
        if self._explicit_model_path and self._explicit_model_path.is_file():
            return self._explicit_model_path
        if self._model_dir.is_dir():
            ggufs = sorted(self._model_dir.glob("*.gguf"))
            if ggufs:
                return ggufs[0]
        return None

    def is_available(self) -> bool:
        if self.resolve_model_path() is None:
            return False
        _preload_cuda_libs()
        try:
            import llama_cpp  # noqa: F401

            return True
        except Exception:
            return False

    def _reset_idle_timer(self) -> None:
        if self._unload_timer is not None:
            self._unload_timer.cancel()
            self._unload_timer = None
        if self._llm is not None and self._idle_unload_seconds > 0:
            timer = threading.Timer(self._idle_unload_seconds, self.unload)
            timer.daemon = True
            timer.start()
            self._unload_timer = timer

    def _get_llm(self) -> Any | None:
        with self._lock:
            if self._llm is not None:
                self._reset_idle_timer()
                return self._llm

            gguf_path = self.resolve_model_path()
            if gguf_path is None:
                return None

            _preload_cuda_libs()
            try:
                import llama_cpp
                from llama_cpp import Llama
            except Exception as exc:
                logger.info("llama-cpp-python unavailable (%s); skipping SLM Route 3.", exc)
                return None

            threads = max(1, min(8, (os.cpu_count() or 4) // 2))
            gpu_layers = detect_gpu_layers(llama_cpp)
            try:
                logger.info(
                    "Loading local GGUF SLM %s (n_gpu_layers=%d, threads=%d)",
                    gguf_path.name,
                    gpu_layers,
                    threads,
                )
                self._llm = Llama(
                    model_path=str(gguf_path),
                    n_ctx=4096,
                    n_threads=threads,
                    n_gpu_layers=gpu_layers,
                    verbose=False,
                )
                self._reset_idle_timer()
                return self._llm
            except Exception as exc:
                if gpu_layers != 0:
                    logger.warning(
                        "GPU SLM load failed (%s); retrying on CPU (n_gpu_layers=0).",
                        exc,
                    )
                    try:
                        self._llm = Llama(
                            model_path=str(gguf_path),
                            n_ctx=4096,
                            n_threads=threads,
                            n_gpu_layers=0,
                            verbose=False,
                        )
                        self._reset_idle_timer()
                        return self._llm
                    except Exception as cpu_exc:
                        logger.warning("CPU SLM fallback also failed: %s", cpu_exc)
                else:
                    logger.warning("Failed to load GGUF SLM %s: %s", gguf_path, exc)
                self._llm = None
                return None

    @staticmethod
    def build_grounded_prompt(query: str, hits: list[SearchHit]) -> str:
        context_lines: list[str] = []
        for hit in hits[:6]:
            e = hit.entry
            meta = f"#{e.id} | {e.entry_type}"
            if e.due_date:
                meta += f" | due {e.due_date} ({e.status})"
            context_lines.append(f"[{meta}] {e.body_text}")

        context_block = "\n".join(context_lines)
        return (
            "You are a strictly grounded and offline personal note assistant. "
            "Your task is to answer the user's query based on the provided "
            "personal note entries. Answer using only the provided entries. "
            "Never invent facts, dates, or URLs. Be concise (2-4 sentences) "
            "and complete.\n\n"
            f"Entries:\n{context_block}\n\n"
            f"Question: {query}\n"
            "Answer:"
        )

    def synthesize(
        self,
        query: str,
        hits: list[SearchHit],
        on_token: Callable[[str], None] | None = None,
    ) -> str | None:
        if not hits:
            return None

        with self._lock:
            llm = self._get_llm()
            if llm is None:
                return None

            prompt = self.build_grounded_prompt(query, hits)
            try:
                if hasattr(llm, "create_chat_completion"):
                    context_block = "\n".join(
                        f"[#{hit.entry.id} | {hit.entry.entry_type}"
                        + (
                            f" | due {hit.entry.due_date} ({hit.entry.status})"
                            if hit.entry.due_date
                            else ""
                        )
                        + f"] {hit.entry.body_text}"
                        for hit in hits[:6]
                    )
                    messages = [
                        {
                            "role": "system",
                            "content": (
                                "You are a strictly grounded and offline personal note assistant. "
                                "Your task is to answer the user's query based on the provided "
                                "personal note entries. Answer using only the provided entries. "
                                "Never invent facts, dates, or URLs. Be concise (2-4 sentences) and complete."
                            ),
                        },
                        {
                            "role": "user",
                            "content": f"Entries:\n{context_block}\n\nQuestion: {query}",
                        },
                    ]
                    if on_token is not None:
                        parts: list[str] = []
                        stream = llm.create_chat_completion(
                            messages=messages,
                            max_tokens=512,
                            temperature=0.1,
                            stream=True,
                        )
                        for chunk in stream:
                            choices = chunk.get("choices") or []
                            delta = choices[0].get("delta", {}) if choices else {}
                            token = str(delta.get("content", ""))
                            if token:
                                parts.append(token)
                                on_token(token)
                        text = "".join(parts).strip()
                    else:
                        result = llm.create_chat_completion(
                            messages=messages,
                            max_tokens=512,
                            temperature=0.1,
                        )
                        choices = result.get("choices") or []
                        msg = choices[0].get("message", {}) if choices else {}
                        text = str(msg.get("content", "")).strip()
                else:
                    result = llm(
                        prompt,
                        max_tokens=512,
                        temperature=0.1,
                        stop=["\nEntries:", "\nQuestion:"],
                    )
                    choices = result.get("choices") or []
                    text = str(choices[0].get("text", "")).strip() if choices else ""
                    if text and on_token is not None:
                        on_token(text)
                self._reset_idle_timer()
                return text or None
            except Exception as exc:
                logger.warning("SLM synthesis failed: %s", exc)
                return None

    def unload(self) -> None:
        with self._lock:
            if self._unload_timer is not None:
                self._unload_timer.cancel()
                self._unload_timer = None
            had_llm = self._llm is not None
            self._llm = None
        if had_llm:
            logger.info("Unloaded local GGUF SLM from memory.")
            gc.collect()
