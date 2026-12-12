"""Remote Whisper transcription (fork addition).

Sends audio to an OpenAI-compatible transcription server (speaches /
faster-whisper on the Unraid host) instead of running WhisperX's Whisper
model inside this container. Set XLIGHT_WHISPER_URL (e.g.
http://192.168.111.189:8020) to enable; XLIGHT_WHISPER_REMOTE_MODEL picks the
server-side model (default Systran/faster-whisper-small).

Only transcription moves out. Forced alignment of known lyric text (the
wav2vec2 step in phonemes.py) still runs in-process: Whisper servers can't
align given text.
"""
from __future__ import annotations

import os
from pathlib import Path

from src.log import get_logger

log = get_logger("xlight.remote_whisper")

DEFAULT_MODEL = "Systran/faster-whisper-small"


def whisper_url() -> str | None:
    url = os.environ.get("XLIGHT_WHISPER_URL", "").strip().rstrip("/")
    return url or None


def remote_model() -> str:
    return os.environ.get("XLIGHT_WHISPER_REMOTE_MODEL", "").strip() or DEFAULT_MODEL


def transcribe_words(
    audio_path: str, language: str | None = "en", timeout: float = 900.0,
) -> tuple[list[dict], str]:
    """Transcribe ``audio_path`` remotely with word timestamps.

    Returns ``(words, language)`` where words are ``{"word", "start", "end"}``
    dicts (seconds), the same shape WhisperX's aligned ``word_segments`` use.
    Raises on HTTP/connection errors so callers can report them.
    """
    import requests

    url = whisper_url()
    if url is None:
        raise RuntimeError("XLIGHT_WHISPER_URL is not set")
    data = {
        "model": remote_model(),
        "response_format": "verbose_json",
        "timestamp_granularities[]": "word",
    }
    if language and language != "auto":
        data["language"] = language
    p = Path(audio_path)
    log.info("remote whisper: %s -> %s (%s)", p.name, url, data["model"])
    with p.open("rb") as fh:
        resp = requests.post(
            f"{url}/v1/audio/transcriptions",
            data=data, files={"file": (p.name, fh)}, timeout=timeout,
        )
    resp.raise_for_status()
    payload = resp.json()
    words: list[dict] = []
    for w in payload.get("words") or []:
        text = (w.get("word") or "").strip()
        if not text or w.get("start") is None or w.get("end") is None:
            continue
        words.append({"word": text, "start": float(w["start"]), "end": float(w["end"])})
    lang = payload.get("language") or (language if language and language != "auto" else "en")
    log.info("remote whisper: %d words, language=%s", len(words), lang)
    return words, lang
