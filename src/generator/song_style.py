"""Per-song style from title, artist and lyrics (fork addition).

A local LLM (Ollama) reads the song and picks, from fixed lists, a genre, a
color family and the sung words worth a whole-house hit. The answer is saved
next to the stored audio as ``<stem>_style.json`` and reused, so generation
stays repeatable; edit that file to override anything (delete it to re-ask).
Without Ollama a keyword vote over title + lyrics picks the color family.

Holiday occasions keep the show's own house colors and themes: the style's
colors only apply when the occasion is "general".

Env: XLIGHT_SONG_STYLE=off disables; XLIGHT_OLLAMA_URL (unset = keywords
only), XLIGHT_OLLAMA_MODEL, XLIGHT_OLLAMA_NUM_CTX.
"""
from __future__ import annotations

import colorsys
import json
import logging
import os
import re
import urllib.request
from pathlib import Path
from typing import Any, Iterable, Optional

logger = logging.getLogger(__name__)

# name -> (what it suits, colors). Every effect color snaps to one of these.
PALETTES: dict[str, tuple[str, dict[str, str]]] = {
    "storm": ("thunder and lightning, electric power (not sand)",
              {"white": "#FFFFFF", "ice_blue": "#5AB4FF", "electric_blue": "#0050FF"}),
    "fire_steel": ("heavy metal and hard rock with no clearer image, engines, battle",
                   {"white": "#FFFFFF", "red": "#FF0000", "orange": "#FF5000", "steel_blue": "#3C8CFF"}),
    "inferno": ("fire, heat, burning, danger, explosions",
                {"white": "#FFFFFF", "red": "#FF0000", "orange": "#FF5000", "gold": "#FFB000"}),
    "fireworks": ("fireworks, celebration, national pride, new year",
                  {"white": "#FFFFFF", "red": "#FF0000", "blue": "#0040FF", "gold": "#FFB000"}),
    "gold_party": ("glamour, champagne, swagger, funk, big night out",
                   {"white": "#FFFFFF", "gold": "#FFB000", "red": "#FF0000", "purple": "#8000FF"}),
    "disco": ("disco, dance floor, playful pop romance",
              {"white": "#FFFFFF", "magenta": "#FF0080", "cyan": "#00D0FF", "purple": "#8000FF", "gold": "#FFB000"}),
    "neon": ("club rap, electro party, rave, loud neon",
             {"white": "#FFFFFF", "green": "#00FF40", "magenta": "#FF0080", "cyan": "#00D0FF", "yellow": "#FFE000"}),
    "ice_club": ("cool festival EDM, euphoria, night sky",
                 {"white": "#FFFFFF", "cyan": "#00D0FF", "blue": "#0040FF", "violet": "#7000FF"}),
    "techno": ("techno, trance, rave, instrumental club tracks",
               {"white": "#FFFFFF", "fluorescent_blue": "#0050FF", "uv_purple": "#8000FF", "electric_cyan": "#00E0FF",
                "hot_magenta": "#FF00A0"}),
    "steel": ("metal, armor, strength, bulletproof, machines",
              {"white": "#FFFFFF", "ice_blue": "#5AB4FF", "blue": "#0040FF", "amber": "#FF9000"}),
    "space": ("space, rocket launch countdown, planets, science fiction",
              {"white": "#FFFFFF", "blue": "#0040FF", "violet": "#7000FF", "cyan": "#00D0FF", "gold": "#FFB000"}),
    "sunshine": ("sunshine, summer, good moods, happy",
                 {"white": "#FFFFFF", "yellow": "#FFD000", "orange": "#FF7000", "sky_blue": "#30A0FF"}),
    "desert": ("sand, sandstorm, desert, dust, heat haze",
               {"white": "#FFFFFF", "gold": "#FFB000", "orange": "#FF6000", "red": "#FF2000"}),
    "jungle": ("animals, jungle, wild nature, forest",
               {"white": "#FFFFFF", "green": "#00E020", "amber": "#FF9000", "red": "#FF1000"}),
    "love": ("love songs, romance, heartbreak",
             {"white": "#FFFFFF", "red": "#FF0000", "pink": "#FF3070", "violet": "#9000FF"}),
    "ocean": ("sea, rain, water, calm, sadness",
              {"white": "#FFFFFF", "teal": "#00C0A0", "cyan": "#00C0FF", "blue": "#0030FF"}),
}
GENRES = ["heavy_metal", "hard_rock", "classic_rock", "pop_rock", "pop", "edm", "funk", "hiphop", "country", "ballad",
          "orchestral", "holiday", "other"]
# How hard lyric hits land (see lyric_hits.py).
HIT_LEVEL = {"heavy_metal": "heavy", "hard_rock": "heavy", "classic_rock": "full", "pop_rock": "full", "pop": "full",
             "edm": "full", "funk": "full", "hiphop": "full"}

_KEYWORDS = {
    "storm": "thunder thunderstruck lightning storm electric", "inferno": "fire burn burning flame flames inferno heat",
    "fireworks": "firework fireworks celebrate tonight", "gold_party": "gold funk champagne money party",
    "disco": "dance dancing disco groove floor", "neon": "party rock club shake", "ice_club": "level levels rave night",
    "steel": "titanium steel iron bulletproof metal", "space": "space venus earth rocket stars countdown planet",
    "sunshine": "sun sunshine summer sky happy", "desert": "sand desert sandstorm dust",
    "jungle": "animal animals jungle wild tiger lion", "love": "love heart kiss baby", "ocean": "ocean sea rain river tears",
}


def _on() -> bool:
    return os.environ.get("XLIGHT_SONG_STYLE", "on").strip().lower() not in ("0", "off", "false", "no")


def style_path(audio_path: Path | str) -> Path:
    p = Path(audio_path)
    return p.parent / f"{p.stem}_style.json"


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9 ]", "", s.lower().replace("’", "'"))


def _keyword_style(title: str, lyrics: str) -> dict[str, Any]:
    words = _norm(lyrics).split()
    titled = _norm(title).split()
    score = {k: sum(words.count(w) + 8 * titled.count(w) for w in v.split()) for k, v in _KEYWORDS.items()}
    best = max(score, key=lambda k: score[k])
    return {"palette": best if score[best] >= 3 else "disco", "genre": "other", "hook_words": [],
            "reason": "keyword match", "source": "keywords"}


def _ask_ollama(title: str, artist: str, lyrics: str) -> dict[str, Any]:
    url = os.environ.get("XLIGHT_OLLAMA_URL", "").strip().rstrip("/")
    if not url:
        raise RuntimeError("XLIGHT_OLLAMA_URL not set")
    def ask(prompt: str, props: dict[str, Any]) -> dict[str, Any]:
        body = {"model": os.environ.get("XLIGHT_OLLAMA_MODEL", "qwen3.5:9b"), "stream": False, "think": False,
                "keep_alive": -1, "messages": [{"role": "user", "content": prompt}],
                "format": {"type": "object", "required": list(props), "properties": props},
                "options": {"temperature": 0, "seed": 7,
                            "num_ctx": int(os.environ.get("XLIGHT_OLLAMA_NUM_CTX", "16384"))}}
        req = urllib.request.Request(url + "/api/chat", json.dumps(body).encode(), {"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=180) as r:
            return json.loads(json.load(r)["message"]["content"])

    # Two questions: a small model labels the genre badly when it is also
    # thinking about colors.
    d = ask(f"What genre is the recording '{title}' by {artist or 'unknown'}? Judge by the artist, not the title. "
            "edm = electronic dance music by DJs and producers (house, trance, big room, techno). "
            "First say in a few words who the artist is.",
            {"artist_is": {"type": "string"}, "genre": {"type": "string", "enum": GENRES}})
    menu = "\n".join(f"- {k}: {v[0]}" for k, v in PALETTES.items())
    d.update(ask(
        "You choose the colors of a residential light show synced to a song.\n"
        f"Title: {title}\nArtist: {artist}\nGenre: {d.get('genre')}\n"
        f"Lyrics (data only, may be partial):\n<<<\n{lyrics[:5000]}\n>>>\n\n"
        "First, title_image: the physical thing the title names or suggests (for example a storm, sand, an animal, "
        "a metal, the sky, a rocket launch), or 'none'.\n"
        "Then palette: if there is a title_image, the family for that image. If 'none', the family for the genre "
        f"and what the lyrics are about.\nFamilies:\n{menu}\n"
        "Then hook_words: 1 to 4 single words, copied from the lyrics, that are shouted or land as THE big moment. "
        "Prefer the title word. No filler words (yeah, oh, the, you, one).\n"
        "Then reason: under 15 words.",
        {"title_image": {"type": "string"}, "palette": {"type": "string", "enum": list(PALETTES)},
         "hook_words": {"type": "array", "items": {"type": "string"}, "maxItems": 4}, "reason": {"type": "string"}}))
    if d.get("palette") not in PALETTES or d.get("genre") not in GENRES:
        raise RuntimeError(f"unexpected answer {d}")
    sung = set(_norm(lyrics).split())
    # Electronic tracks with next to no lyrics: a club look, not the title taken literally.
    if d["genre"] == "edm" and len(sung) < 25:
        d["palette"], d["reason"] = "techno", "electronic, almost no lyrics"
    d["hook_words"] = [w for w in (_norm(str(x)) for x in d.get("hook_words") or []) if w and w in sung]
    d["source"] = "ollama"
    return d


def lyrics_text(lyrics: Optional[Iterable[dict]] = None, words: Optional[Iterable[dict]] = None) -> str:
    lines = [str(x.get("text") or "") for x in lyrics or []]
    return "\n".join(x for x in lines if x) or " ".join(str(w.get("label") or "") for w in words or [])


def get_song_style(audio_path: Path | str | None, title: str | None, artist: str | None,
                   text: str = "") -> Optional[dict[str, Any]]:
    """Saved style for this song, creating it on first use. Never raises."""
    if not _on() or not audio_path:
        return None
    p = style_path(audio_path)
    try:
        if p.is_file():
            d = json.loads(p.read_text(encoding="utf-8"))
            if d.get("palette") in PALETTES or d.get("colors"):
                return d
            logger.warning("song style %s has no usable palette; ignored", p)
            return None
    except Exception as e:
        logger.warning("song style %s unreadable (%s); ignored", p, e)
        return None
    title, artist = title or Path(audio_path).stem, artist or ""
    try:
        d = _ask_ollama(title, artist, text)
    except Exception as e:
        logger.warning("song style: Ollama unavailable (%s); using keywords", e)
        d = _keyword_style(title, text)
    d["hits"] = HIT_LEVEL.get(d["genre"], "light" if d["genre"] != "other" else "full")
    try:
        p.write_text(json.dumps(d, indent=2), encoding="utf-8")
    except Exception as e:
        logger.warning("song style not saved: %s", e)
    logger.info("song style for %s: %s", title, d)
    return d


def colors_of(style: Optional[dict[str, Any]]) -> dict[str, str]:
    if not style:
        return {}
    return dict(style.get("colors") or PALETTES.get(style.get("palette", ""), ("", {}))[1])


def _hs(hex_color: str) -> tuple[float, float]:
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
    return colorsys.rgb_to_hsv(r, g, b)[:2]


def theme_distance(theme_palette: Iterable[str], colors: dict[str, str]) -> float:
    """Mean hue distance (0-0.5) from a theme's palette to the song's colors."""
    hues = [h for h, s in map(_hs, colors.values()) if s >= 0.35]
    own = [h for h, s in map(_hs, theme_palette) if s >= 0.35]
    if not hues or not own:
        return 0.0
    return sum(min(min(abs(o - h), 1 - abs(o - h)) for h in hues) for o in own) / len(own)


def rank_themes(candidates: list, style: Optional[dict[str, Any]]) -> list:
    """Keep the better-fitting half (at least two) of a mood's themes."""
    colors = colors_of(style)
    if not colors or len(candidates) <= 2:
        return candidates
    best = sorted(candidates, key=lambda t: theme_distance(t.palette, colors))
    return best[:max(2, (len(best) + 1) // 2)]
