# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 Gaurav Mishra and Gemini 4 family.

"""All-in-one installer for vault-notes via pyproject.toml.

Performs:
1. Embedding model bootstrap warmup (BAAI/bge-small-en-v1.5 -> data/models/).
2. Smart GPU-aware llama-cpp-python installation (CUDA / CPU) + GGUF model download.
3. KDE Plasma application launcher, ~/.local/bin/vault-notes symlink, and optional autostart.
"""

from __future__ import annotations

import argparse
import logging
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

APP_DIR = Path(__file__).resolve().parent
DATA_DIR = APP_DIR / "data"
MODELS_DIR = DATA_DIR / "models"

EMBEDDING_MODEL = "BAAI/bge-small-en-v1.5"
DEFAULT_SLM_REPO = "Qwen/Qwen2.5-1.5B-Instruct-GGUF"
DEFAULT_SLM_FILE = "qwen2.5-1.5b-instruct-q4_k_m.gguf"

CUDA_BACKENDS_DESC: tuple[tuple[tuple[int, int], str], ...] = (
    ((13, 2), "cu132"),
    ((13, 0), "cu130"),
    ((12, 5), "cu125"),
    ((12, 4), "cu124"),
    ((12, 3), "cu123"),
    ((12, 2), "cu122"),
    ((12, 1), "cu121"),
    ((11, 8), "cu118"),
)

WHEEL_INDEX_BY_BACKEND: dict[str, str] = {
    backend: f"https://abetlen.github.io/llama-cpp-python/whl/{backend}"
    for _, backend in CUDA_BACKENDS_DESC
}
WHEEL_INDEX_BY_BACKEND["cpu"] = "https://abetlen.github.io/llama-cpp-python/whl/cpu"

logger = logging.getLogger("vault-notes-install")


def _configure_logging() -> None:
    root = logging.getLogger()
    if root.handlers:
        return
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(
        logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s", "%H:%M:%S")
    )
    root.addHandler(handler)
    root.setLevel(logging.INFO)


def detect_accelerator() -> str:
    """Detect the best llama-cpp-python wheel backend (cu132..cu118 or cpu)."""
    nvidia_smi = shutil.which("nvidia-smi")
    if nvidia_smi:
        try:
            out = subprocess.check_output(
                [nvidia_smi],
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=3,
            )
            cuda_match = re.search(r"CUDA Version:\s*(\d+)\.(\d+)", out)
            if cuda_match:
                detected = (int(cuda_match.group(1)), int(cuda_match.group(2)))
                for min_ver, backend in CUDA_BACKENDS_DESC:
                    if detected >= min_ver:
                        return backend
        except Exception:
            pass
    return "cpu"


def _candidate_backends(primary: str) -> list[str]:
    """Return ordered fallback wheel backends from primary down to cpu."""
    if primary == "cpu":
        return ["cpu"]
    ordered = [b for _, b in CUDA_BACKENDS_DESC]
    if primary in ordered:
        idx = ordered.index(primary)
        return [*ordered[idx:], "cpu"]
    return [primary, "cpu"]


def warmup_embeddings(model_dir: Path = MODELS_DIR) -> None:
    """Download and cache the offline ONNX embedding model into data/models/."""
    model_dir.mkdir(parents=True, exist_ok=True)
    logger.info("Warming up embedding model %s in %s...", EMBEDDING_MODEL, model_dir)
    from fastembed import TextEmbedding

    list(TextEmbedding(EMBEDDING_MODEL, cache_dir=str(model_dir)).embed(["warmup"]))
    logger.info("Embedding model cached and ready for 100%% offline use.")


def setup_slm(
    model_dir: Path = MODELS_DIR,
    repo_id: str = DEFAULT_SLM_REPO,
    filename: str = DEFAULT_SLM_FILE,
    force_cpu: bool = False,
) -> Path:
    """Install GPU-aware llama-cpp-python wheel (fallback to CPU) and cache GGUF."""
    model_dir.mkdir(parents=True, exist_ok=True)
    backend = "cpu" if force_cpu else detect_accelerator()
    logger.info("Detected accelerator backend for llama-cpp-python: %s", backend)

    candidates = _candidate_backends(backend)

    need_install = True
    try:
        import llama_cpp  # noqa: F401

        if backend == "cpu" or getattr(llama_cpp, "llama_supports_gpu_offload", lambda: False)():
            logger.info("llama-cpp-python is already installed (%s).", backend)
            need_install = False
    except Exception:
        pass

    if need_install:
        installed = False
        if backend != "cpu" and shutil.which("nvcc") and shutil.which("cmake"):
            logger.info(
                "CUDA toolkit detected (nvcc); building llama-cpp-python natively with GGML_CUDA=on..."
            )
            env = os.environ.copy()
            env["CMAKE_ARGS"] = "-DGGML_CUDA=on -DGGML_NATIVE=on"
            res = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "pip",
                    "install",
                    "--no-binary=llama-cpp-python",
                    "llama-cpp-python",
                ],
                env=env,
                check=False,
            )
            installed = res.returncode == 0
            if installed and not Path("/dev/nvidia-uvm").exists():
                logger.info(
                    "Note: if CUDA fails to initialize on Debian, load the UVM module: "
                    "sudo modprobe nvidia-current-uvm"
                )

        if not installed:
            for candidate in candidates:
                index_url = WHEEL_INDEX_BY_BACKEND[candidate]
                logger.info("Installing llama-cpp-python (%s wheel)...", candidate)
                res = subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "pip",
                        "install",
                        "--upgrade",
                        "--only-binary=llama-cpp-python",
                        "--extra-index-url",
                        index_url,
                        "llama-cpp-python",
                    ],
                    check=False,
                )
                if res.returncode == 0:
                    installed = True
                    break
                logger.warning("Wheel install for backend '%s' failed; trying next fallback.", candidate)
        if not installed:
            raise RuntimeError("Failed to install llama-cpp-python.")

    existing = sorted(model_dir.glob("*.gguf"))
    if existing:
        logger.info("Using existing GGUF model: %s", existing[0])
        return existing[0]

    from huggingface_hub import hf_hub_download

    logger.info("Downloading %s (%s) into %s...", repo_id, filename, model_dir)
    downloaded = hf_hub_download(
        repo_id=repo_id,
        filename=filename,
        local_dir=str(model_dir),
    )
    logger.info("SLM model ready: %s", downloaded)
    return Path(downloaded)


def install_desktop_entries(autostart: bool = True) -> None:
    """Install KDE application menu entry, ~/.local/bin/vault-notes, and optional autostart."""
    launcher = APP_DIR / "vault-notes.sh"
    apps_dir = Path.home() / ".local" / "share" / "applications"
    apps_dir.mkdir(parents=True, exist_ok=True)
    desktop_body = (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=Vault Notes\n"
        "Comment=Offline encrypted personal memory & task vault\n"
        f"Exec={launcher}\n"
        f"Path={APP_DIR}\n"
        "Icon=document-edit\n"
        "Terminal=false\n"
        "Categories=Office;Utility;\n"
    )
    (apps_dir / "vault-notes.desktop").write_text(desktop_body, encoding="utf-8")

    local_bin = Path.home() / ".local" / "bin"
    local_bin.mkdir(parents=True, exist_ok=True)
    bin_link = local_bin / "vault-notes"
    if bin_link.is_symlink() or bin_link.exists():
        bin_link.unlink()
    bin_link.symlink_to(launcher)

    logger.info("Installed desktop launcher: %s", apps_dir / "vault-notes.desktop")
    logger.info("Installed CLI symlink: %s", bin_link)

    if autostart:
        auto_dir = Path.home() / ".config" / "autostart"
        auto_dir.mkdir(parents=True, exist_ok=True)
        auto_body = desktop_body.replace(
            f"Exec={launcher}\n",
            f"Exec={launcher} --start-hidden\n",
        )
        (auto_dir / "vault-notes.desktop").write_text(auto_body, encoding="utf-8")
        logger.info("Installed KDE autostart: %s", auto_dir / "vault-notes.desktop")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Bootstrap vault-notes: embeddings warmup, GPU-aware SLM setup, and KDE desktop integration."
    )
    parser.add_argument("--skip-warmup", action="store_true", help="Skip ONNX embedding cache warmup.")
    parser.add_argument("--skip-slm", action="store_true", help="Skip llama-cpp-python + GGUF model setup.")
    parser.add_argument("--cpu-slm", action="store_true", help="Force CPU wheel for llama-cpp-python.")
    parser.add_argument("--slm-repo", default=DEFAULT_SLM_REPO, help="Hugging Face GGUF repo ID.")
    parser.add_argument("--slm-file", default=DEFAULT_SLM_FILE, help="GGUF filename to download.")
    parser.add_argument("--skip-desktop", action="store_true", help="Skip .desktop launcher installation.")
    parser.add_argument("--no-autostart", action="store_true", help="Install launcher without KDE login autostart.")
    return parser


def main(argv: list[str] | None = None) -> int:
    _configure_logging()
    args = _build_parser().parse_args(argv)

    if not args.skip_warmup:
        warmup_embeddings()
    if not args.skip_slm:
        setup_slm(
            repo_id=args.slm_repo,
            filename=args.slm_file,
            force_cpu=args.cpu_slm,
        )
    if not args.skip_desktop:
        install_desktop_entries(autostart=not args.no_autostart)

    logger.info("vault-notes installation tasks complete.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
