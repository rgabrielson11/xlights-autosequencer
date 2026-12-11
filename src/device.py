"""Compute-device selection (fork addition).

XLIGHT_DEVICE        cpu (default) | cuda | auto  -> torch device for Demucs,
                     WhisperX and alignment. cuda/auto fall back to cpu if no GPU.
XLIGHT_WHISPER_MODEL overrides the WhisperX model name (default "base").
"""
from __future__ import annotations

import os


def get_device() -> str:
    want = os.environ.get("XLIGHT_DEVICE", "cpu").strip().lower()
    if want in ("cuda", "gpu", "auto"):
        try:
            import torch
            if torch.cuda.is_available():
                return "cuda"
        except Exception:
            pass
    return "cpu"


def whisper_compute_type(device: str) -> str:
    return "float16" if device == "cuda" else "float32"


def whisper_model_name(default: str = "base") -> str:
    return os.environ.get("XLIGHT_WHISPER_MODEL", "").strip() or default
