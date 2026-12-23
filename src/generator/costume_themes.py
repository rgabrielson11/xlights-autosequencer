"""Costume themes for singing props (fork addition).

A costume in house_style.json can carry two themes:

- ``christmas``: the fixed part colors in ``parts``.
- ``show_colors``: every part takes the colors the rest of the house is really
  showing, section by section, blending from one set to the next. The face is a
  separate Faces effect on the model itself and is never touched.

``theme`` picks one: ``auto`` (default) uses ``auto_themes`` by occasion --
christmas for Christmas sequences, show_colors otherwise. A song's
``<stem>_style.json`` can override it with ``"costume": "christmas"``.
"""
from __future__ import annotations

from collections import Counter
from typing import Any, Iterable, Optional

from src.generator.models import EffectPlacement, frame_align

CHRISTMAS, SHOW = "christmas", "show_colors"
_SKIP = {"Off", "Faces", "Pictures", "Video", "Text"}
# Color rank per part by how many colors a section has; neighbors stay distinct.
_RANKS = {
    1: (0, 0, 0, 0, 0),
    2: (0, 1, 0, 1, 1),
    3: (0, 1, 2, 2, 1),
}
_ORDER = ("Body Outline", "Hat", "Hat Fur", "Scarf", "Cuffs")


def pick_theme(spec: dict[str, Any], occasion: str, song_style: Optional[dict] = None) -> str:
    want = (song_style or {}).get("costume") or spec.get("theme") or CHRISTMAS
    if want == "auto":
        want = (spec.get("auto_themes") or {CHRISTMAS: CHRISTMAS}).get(occasion or "general", SHOW)
    return want if want in (CHRISTMAS, SHOW) else CHRISTMAS


def _nearest(color: str, colors: Iterable[str]) -> str:
    """The show color a dimmed or shifted shade came from."""
    def norm(c: str):
        v = [int(c.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4)]
        m = max(v) or 1
        return [x / m for x in v]
    a = norm(color)
    return min(colors, key=lambda c: sum((x - y) ** 2 for x, y in zip(a, norm(c))))


def section_colors(placements: dict[str, list[EffectPlacement]], spans: list[tuple[int, int]],
                   show_set: list[str], skip) -> list[list[str]]:
    """Per span, the show's colors by how much of the house wears them (white left out)."""
    chroma = [c.upper() for c in show_set if c.upper() not in ("#FFFFFF", "#FFE2B0")]
    tally = [Counter() for _ in spans]
    if not chroma:
        return [["#FFFFFF"] for _ in spans]
    names = chroma + ["#FFFFFF"]
    memo: dict[str, str] = {}
    for name, ps in placements.items():
        if skip(name):
            continue
        for p in ps:
            if p.effect_name in _SKIP or getattr(p, "submodel", None) or not p.color_palette:
                continue
            cs = {memo.setdefault(c, _nearest(c, names)) for c in p.color_palette}
            for i, (a, b) in enumerate(spans):
                over = min(b, p.end_ms) - max(a, p.start_ms)
                if over > 0:
                    for c in cs - {"#FFFFFF"}:
                        tally[i][c] += over / len(cs)
    out, last = [], chroma[:3]
    for t in tally:
        total = sum(t.values())
        got = [c for c, v in t.most_common(3) if v >= 0.08 * total] if total else []
        last = got or last
        out.append(last)
    return out


def show_costume(model: str, parts: list[str], spans: list[tuple[int, int]], colors: list[list[str]],
                 sharp: list[int], blend_ms: int = 700) -> list[EffectPlacement]:
    """On effects per part, joined by short color blends so he never goes dark."""
    parts = sorted(parts, key=lambda p: _ORDER.index(p) if p in _ORDER else 99)
    out: list[EffectPlacement] = []
    for part in parts:
        k = _ORDER.index(part) if part in _ORDER else len(_ORDER) - 1
        runs: list[list] = []
        for (a, b), cs in zip(spans, colors):
            c = cs[_RANKS[min(3, len(cs))][k]]
            if runs and runs[-1][2] == c:
                runs[-1][1] = b
            else:
                runs.append([a, b, c])
        for i, (a, b, c) in enumerate(runs):
            soft = i and not any(abs(a - s) <= 200 for s in sharp)
            nxt = i + 1 < len(runs) and not any(abs(b - s) <= 200 for s in sharp)
            half = lambda x, y: min(blend_ms, (y - x) // 3) // 2
            start = a
            if soft:
                h = min(half(a, b), half(*runs[i - 1][:2]))
                start = frame_align(a + h)
                out.append(EffectPlacement(
                    "Color Wash", "Color Wash", model, frame_align(a - h), start,
                    parameters={"E_TEXTCTRL_ColorWash_Cycles": "1.0", "E_CHECKBOX_ColorWash_CircularPalette": "0"},
                    color_palette=[runs[i - 1][2], c], submodel=part))
            end = frame_align(b - min(half(a, b), half(*runs[i + 1][:2]))) if nxt else b
            out.append(EffectPlacement("On", "On", model, start, end, parameters={
                "E_TEXTCTRL_Eff_On_Start": "100", "E_TEXTCTRL_Eff_On_End": "100"},
                color_palette=[c], submodel=part))
    return out


def apply_costume_themes(all_placements: dict[str, list[EffectPlacement]], style, show_set: list[str],
                         occasion: str, song_style: Optional[dict], sections: list, duration_ms: int,
                         sharp: list[int]) -> dict[str, str]:
    """Re-dress each costumed prop whose theme is show_colors. Returns the theme used per prop."""
    used: dict[str, str] = {}
    if style is None or not style.costumes:
        return used
    keep = list(style.always_lit.get("props") or []) + list(style.costumes)
    starts = sorted({int(s.start_ms) for s in sections} | {0})
    spans = [(a, b) for a, b in zip(starts, starts[1:] + [int(duration_ms)]) if b > a]
    ranked = None
    for model, spec in style.costumes.items():
        ps = all_placements.get(model)
        if not ps:
            continue
        used[model] = pick_theme(spec, occasion, song_style)
        if used[model] != SHOW:
            continue
        parts = sorted({p.submodel for p in ps if p.submodel})
        if not parts:
            continue
        if ranked is None:
            ranked = section_colors(all_placements, spans, show_set, lambda n: style.matches(n, keep))
        all_placements[model] = [p for p in ps if not p.submodel] + show_costume(model, parts, spans, ranked, sharp)
    return used
