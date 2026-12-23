"""Fork: save an exported sequence into an xLights show folder and render it.

Talks to tools/render_service (headless xLights) at XLIGHT_RENDER_URL. Without
that setting the Export screen behaves as before (download only).
"""
from __future__ import annotations

import base64
import json
import os
import urllib.error
import urllib.request
from pathlib import Path

from flask import jsonify

from . import api_v1
from src.review.storage.library import load_library


def render_url() -> str:
    return os.environ.get("XLIGHT_RENDER_URL", "").strip().rstrip("/")


def _call(path: str, body: dict | None = None, timeout: int = 1000) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(render_url() + path, data, {"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        try:
            msg = json.load(e).get("error")
        except Exception:
            msg = None
        raise RuntimeError(msg or f"render service: HTTP {e.code}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise RuntimeError(f"render service not reachable: {e}") from None


def publish(show: str, name: str, xsq: Path, audio: Path) -> dict:
    """Save + render. Raises RuntimeError when nothing was saved."""
    return _call("/publish", {
        "show": show, "name": name, "audio_name": audio.name,
        "xsq_b64": base64.b64encode(xsq.read_bytes()).decode(),
        "audio_b64": base64.b64encode(audio.read_bytes()).decode()})


@api_v1.route("/shows", methods=["GET"])
def list_shows():
    """Show folders the Export screen can save to, and the one used last."""
    if not render_url():
        return jsonify({"shows": [], "last": None}), 200
    try:
        names = _call("/shows", timeout=5)["shows"]
    except RuntimeError as e:
        return jsonify({"shows": [], "last": None, "error": str(e)}), 200
    prefs = load_library().get("preferences") or {}
    return jsonify({"shows": names, "last": prefs.get("publish_show"),
                    "matrix_mode": prefs.get("matrix_mode") or "effects"}), 200
