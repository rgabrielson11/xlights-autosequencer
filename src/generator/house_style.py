"""House style profile (fork addition).

A per-show JSON profile (``house_style.json``) that nudges the generator
toward how this show is usually sequenced by hand:

* Prop roles (phase 1): ``featured`` props get their own 08_HERO group,
  ``ensemble`` props are only driven as groups (never as heroes), and
  ``extra_groups`` adds families the auto-grouper misses. ``prop_shapes``
  overrides a group's shape (e.g. Custom snowflakes are radial, not outline)
  so the variant scorer's prop-suitability check sees the real shape.
* Effects by shape (phase 2): ``effects_by_shape`` / ``prop_effects`` give
  relative weights per base effect. The rotation engine blends that into the
  variant score, then makes a seeded weighted-random pick among the
  near-top candidates instead of always taking the argmax. The seed includes
  ``GenerationConfig.variation_seed``, so a reroll changes the picks.

Where the profile lives: ``$XLIGHT_HOUSE_STYLE`` (a path, or off/0/false to
disable), else ``$XLIGHT_LAYOUT_DIR/house_style.json``. With no profile
nothing changes: grouping and rotation behave exactly like upstream.
"""
from __future__ import annotations

import json
import logging
import math
import os
import random
import re
import zlib
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

_OFF_VALUES = {"0", "off", "false", "no", "none", "disabled"}


@dataclass
class HouseStyle:
    path: Path | None = None
    featured: list[str] = field(default_factory=list)
    ensemble: list[str] = field(default_factory=list)
    prop_shapes: dict[str, str] = field(default_factory=dict)
    extra_groups: list[dict[str, Any]] = field(default_factory=list)
    # Props kept out of every power group (so no section/beat/whole-house
    # effects land on them), e.g. a singing-face prop that should only carry
    # its Faces effect. Vocal placements work on props directly, not groups.
    exclude_from_groups: list[str] = field(default_factory=list)
    # Per-prop subModel colors, e.g. {"Gingerbread Man": {"parts": {"Hat": "#FF0000"},
    # "steady": ["Body Outline"], "looks": ["steady", "sparkle", "shimmer"]}}.
    costumes: dict[str, dict[str, Any]] = field(default_factory=dict)
    # Split long Faces effects at section boundaries (at a gap between words).
    split_faces_at_sections: bool = False
    # Break any effect held longer than this many bars into bar-aligned
    # chunks that each change (palette rotates; whole-house layers take
    # turns). 0 = off (upstream: base/sustained effects span the section).
    max_hold_bars: int = 0
    # Props kept out of the whole-house/beat groups (tiers 1-5) only; they
    # keep their own prop/hero groups (tiers 6-8).
    keep_out_of_house_washes: list[str] = field(default_factory=list)
    # Highlight props ({"props": [...], "effects": {name: weight}}): out of
    # every group, sequenced directly, changing effect per lyric line.
    highlights: dict[str, Any] = field(default_factory=dict)
    # Per-section motifs, e.g. {"beat_pulse": {...}, "wave": {...}}.
    motifs: dict[str, Any] = field(default_factory=dict)
    # Color set every effect color snaps to: {"set": {name: hex}, "warm_white": name}.
    colors: dict[str, Any] = field(default_factory=dict)
    # Props that may show lyric-matched Pictures (globs); empty = upstream (Matrix + Mega Tree).
    pictures_on: list[str] = field(default_factory=list)
    # {"props": [...], "keep": [...]}: elements made only of these props keep only these effects.
    media_only: dict[str, Any] = field(default_factory=dict)
    # {"group": name, "keep": [...]}: whole-house group for lyric hits, and
    # elements that stay lit through their blackouts (see lyric_hits.py).
    lyric_hits: dict[str, Any] = field(default_factory=dict)
    # {"lanes": [{"props": [...], "as": kind}]}: order props join a quiet intro (intro_build.py).
    intro_build: dict[str, Any] = field(default_factory=dict)
    # {"props": [...], "color": name-or-hex, "level": 0-100}: props that never
    # go dark. A whole-song steady On sits on the bottom row of the sequence,
    # so the show's effects still play on top and it shows through wherever
    # they are dark.
    always_lit: dict[str, Any] = field(default_factory=dict)
    effects_by_shape: dict[str, dict[str, float]] = field(default_factory=dict)
    prop_effects: dict[str, dict[str, float]] = field(default_factory=dict)
    # Share of the final score that comes from the house-style table (0-1).
    weight: float = 0.25
    # House-style score for an effect a table does not list (0-1).
    unlisted_score: float = 0.25
    # Weighted pick: candidates within `pick_window` of the top score are
    # eligible; weight = exp((score - top) / pick_temperature).
    pick_window: float = 0.20
    pick_temperature: float = 0.10

    @classmethod
    def from_dict(cls, data: dict[str, Any], path: Path | None = None) -> "HouseStyle":
        roles = data.get("roles", {}) or {}
        rotation = data.get("rotation", {}) or {}
        return cls(
            path=path,
            featured=list(roles.get("featured", [])),
            ensemble=list(roles.get("ensemble", [])),
            prop_shapes=dict(data.get("prop_shapes", {}) or {}),
            extra_groups=list(data.get("extra_groups", []) or []),
            exclude_from_groups=list(data.get("exclude_from_groups", []) or []),
            costumes={k: dict(v) for k, v in (data.get("costumes", {}) or {}).items()},
            split_faces_at_sections=bool(data.get("split_faces_at_sections", False)),
            max_hold_bars=int(data.get("max_hold_bars", 0) or 0),
            keep_out_of_house_washes=list(data.get("keep_out_of_house_washes", []) or []),
            highlights=dict(data.get("highlights", {}) or {}),
            motifs=dict(data.get("motifs", {}) or {}),
            colors=dict(data.get("colors", {}) or {}),
            pictures_on=list(data.get("pictures_on", []) or []),
            media_only=dict(data.get("media_only", {}) or {}),
            always_lit=dict(data.get("always_lit", {}) or {}),
            lyric_hits=dict(data.get("lyric_hits", {}) or {}),
            intro_build=dict(data.get("intro_build", {}) or {}),
            effects_by_shape={k: dict(v) for k, v in (data.get("effects_by_shape", {}) or {}).items()},
            prop_effects={k: dict(v) for k, v in (data.get("prop_effects", {}) or {}).items()},
            weight=float(rotation.get("weight", 0.25)),
            unlisted_score=float(rotation.get("unlisted_score", 0.25)),
            pick_window=float(rotation.get("pick_window", 0.20)),
            pick_temperature=float(rotation.get("pick_temperature", 0.10)),
        )

    # ── matching helpers ────────────────────────────────────────────────
    @staticmethod
    def matches(name: str, patterns: list[str]) -> bool:
        return any(fnmatchcase(name, p) for p in patterns)

    def shape_for_prop(self, name: str) -> str | None:
        for pattern, shape in self.prop_shapes.items():
            if fnmatchcase(name, pattern):
                return shape
        return None

    def shape_override(self, members: list[str]) -> str | None:
        """Shape shared by every member per ``prop_shapes``, else None."""
        shapes = {self.shape_for_prop(m) for m in members}
        if len(shapes) == 1 and None not in shapes:
            return shapes.pop()
        return None

    def effect_table(self, group: Any) -> dict[str, float] | None:
        members = list(getattr(group, "members", []) or [])
        if len(members) == 1:
            for pattern, table in self.prop_effects.items():
                if fnmatchcase(members[0], pattern):
                    return table
        shape = self.shape_override(members) or getattr(group, "prop_type", None)
        return self.effects_by_shape.get(shape or "")

    # ── phase 2: scoring and picking ────────────────────────────────────
    def house_effects(self, group: Any, min_share: float = 0.5) -> set[str]:
        """Base effects this group's table rates at >= ``min_share`` of its
        top weight (the core house effects, kept eligible under
        focused_vocabulary working sets)."""
        table = self.effect_table(group) or {}
        top = max(table.values(), default=0) or 1.0
        return {e for e, w in table.items() if w / top >= min_share}

    def score(self, base_effect: str, group: Any) -> float | None:
        """House-style fit of ``base_effect`` on ``group`` (0-1), or None if
        the profile has no table for this group (leave scores untouched)."""
        table = self.effect_table(group)
        if not table:
            return None
        top = max(table.values()) or 1.0
        w = table.get(base_effect)
        return (w / top) if w is not None else self.unlisted_score

    def blend(self, results: list[tuple], group: Any) -> list[tuple]:
        """Blend the house-style score into scored (variant, score, breakdown)
        results and re-sort descending."""
        if not results or self.weight <= 0:
            return results
        out = []
        for v, s, b in results:
            hs = self.score(v.base_effect, group)
            if hs is None:
                return results
            nb = dict(b)
            nb["house_style"] = hs
            out.append((v, s * (1.0 - self.weight) + hs * self.weight, nb))
        out.sort(key=lambda x: x[1], reverse=True)
        return out

    def pick(self, results: list[tuple], seed_key: str) -> tuple:
        """Seeded weighted-random pick among near-top results (sorted desc)."""
        top = results[0][1]
        floor = max(top - self.pick_window, min(0.3, top))
        candidates = [r for r in results if r[1] >= floor] or [results[0]]
        if len(candidates) == 1:
            return candidates[0]
        t = max(self.pick_temperature, 1e-6)
        weights = [math.exp((r[1] - top) / t) for r in candidates]
        rng = random.Random(zlib.crc32(seed_key.encode("utf-8")))
        return rng.choices(candidates, weights=weights, k=1)[0]


# ── loading ─────────────────────────────────────────────────────────────

_cache: dict[str, tuple[float, HouseStyle]] = {}


def house_style_path() -> Path | None:
    env = os.environ.get("XLIGHT_HOUSE_STYLE", "").strip()
    if env.lower() in _OFF_VALUES:
        return None
    if env:
        return Path(env)
    layout_dir = os.environ.get("XLIGHT_LAYOUT_DIR", "").strip()
    return Path(layout_dir) / "house_style.json" if layout_dir else None


def load_house_style(path: str | Path | None = None) -> HouseStyle | None:
    """Load (and cache by mtime) the house style profile, or None."""
    p = Path(path) if path else house_style_path()
    if p is None or not p.is_file():
        return None
    try:
        mtime = p.stat().st_mtime
        cached = _cache.get(str(p))
        if cached and cached[0] == mtime:
            return cached[1]
        style = HouseStyle.from_dict(json.loads(p.read_text(encoding="utf-8")), path=p)
        _cache[str(p)] = (mtime, style)
        log.info("house style loaded from %s", p)
        return style
    except Exception as e:  # a broken profile must never break generation
        log.warning("house style %s ignored: %s", p, e)
        return None


# ── phase 1: prop roles applied to power groups ─────────────────────────

def _label(name: str) -> str:
    return re.sub(r"[^\w]", "_", name)


def apply_to_groups(groups: list, props: list, style: HouseStyle | None = None) -> list:
    """Apply prop roles, extra groups and shape overrides to power groups."""
    style = style if style is not None else load_house_style()
    if style is None:
        return groups

    from src.grouper.grouper import PowerGroup
    from src.grouper.layout import dominant_prop_type

    # Excluded props leave every group first, and are never added back below.
    excluded = list(style.exclude_from_groups) + list(style.highlights.get("props", []) or [])
    if excluded:
        for g in groups:
            g.members = [m for m in g.members if not style.matches(m, excluded)]
        groups = [g for g in groups if g.members]
        props = [p for p in props if not style.matches(p.name, excluded)]
    if style.keep_out_of_house_washes:
        for g in groups:
            if g.tier <= 5:
                g.members = [m for m in g.members if not style.matches(m, style.keep_out_of_house_washes)]
        groups = [g for g in groups if g.members]

    by_name = {p.name: p for p in props}
    names = [p.name for p in props]

    # Ensemble props are never heroes.
    if style.ensemble:
        for g in groups:
            if g.tier == 8:
                g.members = [m for m in g.members if not style.matches(m, style.ensemble)]
        groups = [g for g in groups if g.members]

    existing = {g.name for g in groups}
    solo_heroes = {g.members[0] for g in groups if g.tier == 8 and len(g.members) == 1}

    # Featured props each get a solo hero group.
    for n in names:
        if n in solo_heroes or not style.matches(n, style.featured):
            continue
        gname = f"08_HERO_{_label(n)}"
        if gname in existing:
            continue
        groups.append(PowerGroup(name=gname, tier=8, members=[n],
                                 prop_type=dominant_prop_type([by_name[n]])))
        existing.add(gname)

    # Extra groups the auto-grouper misses.
    for spec in style.extra_groups:
        gname = spec.get("name")
        if not gname or gname in existing:
            continue
        members = [n for n in names if style.matches(n, list(spec.get("members", [])))]
        if len(members) < int(spec.get("min_members", 2)):
            continue
        groups.append(PowerGroup(name=gname, tier=int(spec.get("tier", 6)), members=members,
                                 prop_type=dominant_prop_type([by_name[m] for m in members])))
        existing.add(gname)

    # Shape overrides (all members must agree), rotation tiers 5-8 only:
    # tiers 1-4 are canvases/partitions and keep the grouper's own shape.
    for g in groups:
        if g.tier < 5:
            continue
        shape = style.shape_override(g.members)
        if shape:
            g.prop_type = shape

    return groups


# ── singing-prop costumes (fork) ─────────────────────────────────────────

# A "look" keeps the part's own color fully lit and only changes texture,
# so the costume never goes dark; it changes at every section boundary.
_COSTUME_LOOKS: dict[str, dict[str, Any]] = {
    "steady": {"parameters": {}, "music_sparkles": 0},
    "sparkle": {"parameters": {}, "music_sparkles": 40},
    "shimmer": {"parameters": {"E_CHECKBOX_On_Shimmer": "1"}, "music_sparkles": 0},
}


def place_costumes(props: list, sections: list, duration_ms: int, style: HouseStyle | None) -> dict[str, list]:
    """On effects per costume part (subModel), one per section, looks rotating by section."""
    from src.generator.models import EffectPlacement

    result: dict[str, list] = {}
    if style is None or not style.costumes:
        return result
    spans = sorted((int(s.start_ms), int(s.end_ms)) for s in sections) or [(0, duration_ms)]
    # Cover the whole song: stretch the first/last section to the song edges
    # and close gaps by extending each span to the next one's start.
    spans[0] = (0, spans[0][1]); spans[-1] = (spans[-1][0], max(spans[-1][1], duration_ms))
    spans = [(a, spans[i + 1][0] if i + 1 < len(spans) else b) for i, (a, b) in enumerate(spans)]
    by_name = {p.name: p for p in props}
    for model, spec in style.costumes.items():
        prop = by_name.get(model)
        if prop is None:
            continue
        available = {sm.name for sm in getattr(prop, "sub_models", []) or []}
        parts = {k: v for k, v in (spec.get("parts") or {}).items() if k in available}
        if not parts:
            log.warning("costume for %s: none of its parts are subModels of the model", model)
            continue
        part_spans = [(0, duration_ms)] if spec.get("whole_song") else spans
        steady = set(spec.get("steady") or [])
        looks = [l for l in (spec.get("looks") or ["steady", "sparkle", "shimmer"]) if l in _COSTUME_LOOKS] or ["steady"]
        out = []
        for i, (start, end) in enumerate(part_spans):
            if end <= start:
                continue
            look = _COSTUME_LOOKS[looks[i % len(looks)]]
            for part, color in parts.items():
                lk = _COSTUME_LOOKS["steady"] if part in steady else look
                out.append(EffectPlacement(
                    effect_name="On", xlights_id="On", model_or_group=model,
                    start_ms=start, end_ms=end, parameters=dict(lk["parameters"]),
                    color_palette=[color], music_sparkles=lk["music_sparkles"],
                    sparkle_color="#FFFFFF" if lk["music_sparkles"] else None,
                    submodel=part,
                ))
        result[model] = out
    return result


def place_always_lit(props: list, duration_ms: int, style: HouseStyle | None) -> dict[str, list]:
    """One whole-song steady On per always-lit prop (see HouseStyle.always_lit).

    The writer sorts these props to the top of the element list, which xLights
    renders underneath everything else (ModelBlending is on), so group effects
    still play over the prop and this color shows wherever they are dark.
    """
    from src.generator.models import EffectPlacement

    result: dict[str, list] = {}
    if style is None or duration_ms <= 0:
        return result
    pats = list(style.always_lit.get("props") or [])
    if not pats:
        return result
    color = str(style.always_lit.get("color") or "warm_white")
    color = (style.colors.get("set") or {}).get(color, color)
    if not color.startswith("#"):
        color = "#FFE2B0"
    level = str(int(max(1, min(100, int(style.always_lit.get("level", 100))))))
    for prop in props:
        name = getattr(prop, "name", None)
        if not name or not style.matches(name, pats):
            continue
        result[name] = [EffectPlacement(
            effect_name="On", xlights_id="On", model_or_group=name,
            start_ms=0, end_ms=duration_ms,
            parameters={"E_TEXTCTRL_Eff_On_Start": level, "E_TEXTCTRL_Eff_On_End": level},
            color_palette=[color],
        )]
    if not result:
        log.warning("always_lit: no layout props match %s", pats)
    return result


def split_faces_at_sections(placements: list, boundaries: list[int], words: list[dict] | None) -> list:
    """Split Faces placements at section boundaries, moved to the nearest gap between words."""
    import copy
    gaps = []
    ws = sorted(words or [], key=lambda w: w["start_ms"])
    for a, b in zip(ws, ws[1:]):
        if b["start_ms"] > a["end_ms"]:
            gaps.append((a["end_ms"] + b["start_ms"]) // 2)
    out = []
    for p in placements:
        if p.effect_name != "Faces":
            out.append(p); continue
        cuts = []
        for b in boundaries:
            if p.start_ms < b < p.end_ms:
                c = min(gaps, key=lambda g: abs(g - b)) if gaps else b
                if p.start_ms + 500 < c < p.end_ms - 500 and abs(c - b) <= 4000:
                    cuts.append(c)
        edges = [p.start_ms] + sorted(set(cuts)) + [p.end_ms]
        for a, b in zip(edges, edges[1:]):
            q = copy.copy(p); q.parameters = dict(p.parameters); q.start_ms, q.end_ms = a, b
            out.append(q)
    return out


# ── break long holds (fork) ──────────────────────────────────────────────

_HOLD_EXEMPT = {"Off", "Faces", "Text", "Pictures", "Video"}


def hold_cut_points(lyric_lines: list[dict] | None, words: list[dict] | None,
                    beat_times: list[int], bar_times: list[int], duration_ms: int,
                    fallback_bars: int) -> list[int]:
    """Song-wide change points for long-held effects, following the vocals.

    Lyric line starts (snapped to the nearest beat) are the main points;
    where the singing stops for more than two bars, the end of the last word
    is a point too. Only stretches with no vocal points for longer than
    ``fallback_bars`` bars (instrumentals) get bar-count points. Points less
    than a bar apart are merged.
    """
    import bisect
    beats = sorted(int(t) for t in beat_times)
    bars = sorted(int(t) for t in bar_times)
    bar_len = (bars[-1] - bars[0]) / (len(bars) - 1) if len(bars) > 1 else 2000

    def snap(t: int) -> int:
        if not beats:
            return int(t)
        i = bisect.bisect_left(beats, t)
        c = [beats[j] for j in (i - 1, i) if 0 <= j < len(beats)]
        return min(c, key=lambda b: abs(b - t))

    pts: list[int] = []
    if lyric_lines:
        pts += [snap(int(l["t_ms"])) for l in lyric_lines if l.get("text", "").strip()]
    elif words:
        ws = sorted(words, key=lambda w: w["start_ms"])
        pts += [snap(ws[0]["start_ms"])] if ws else []
        pts += [snap(b["start_ms"]) for a, b in zip(ws, ws[1:]) if b["start_ms"] - a["end_ms"] > 700]
    ws = sorted(words or [], key=lambda w: w["start_ms"])
    for a, b in zip(ws, ws[1:] + [{"start_ms": duration_ms}]):
        if b["start_ms"] - a["end_ms"] > 2 * bar_len:
            pts.append(snap(int(a["end_ms"])))
    pts = sorted(set(p for p in pts if 0 < p < duration_ms))

    if fallback_bars > 0 and bars:
        fill = []
        for a, b in zip([0] + pts, pts + [duration_ms]):
            inside = [t for t in bars if a + bar_len / 2 < t < b - bar_len / 2]
            if len(inside) >= fallback_bars:
                cuts = inside[fallback_bars - 1::fallback_bars]
                if cuts and len([t for t in inside if t > cuts[-1]]) < fallback_bars // 2:
                    cuts = cuts[:-1]
                fill += cuts
        pts = sorted(set(pts + fill))

    merged: list[int] = []
    for t in pts:
        if not merged or t - merged[-1] >= bar_len * 0.9:
            merged.append(t)
    return merged


def break_long_holds(group_effects: dict[str, list], cut_points: list[int], min_len_ms: int = 1500,
                     exempt_groups: set[str] | None = None) -> int:
    """Split placements at the song's change points (see hold_cut_points), varying each chunk.

    Chunk k rotates the palette by k (new lead color). On 01_BASE_All the
    stacked composite layers (layer != 0) take turns: chunk k keeps a layer
    only when (layer + k) is even. Fades stay on the true first/last chunk.
    Faces/Text/Pictures/Video/Off and subModel effects are left alone.
    Returns the number of placements split.
    """
    import copy
    if not cut_points:
        return 0
    exempt_groups = exempt_groups or set()
    split = 0
    for gname, placements in group_effects.items():
        if gname in exempt_groups:
            continue
        out = []
        for p in placements:
            if p.effect_name in _HOLD_EXEMPT or getattr(p, "submodel", None):
                out.append(p); continue
            cuts = [c for c in cut_points if p.start_ms + min_len_ms <= c <= p.end_ms - min_len_ms]
            if not cuts:
                out.append(p); continue
            edges = [p.start_ms] + cuts + [p.end_ms]
            split += 1
            stack_layer = gname.startswith("01_BASE_All") and getattr(p, "layer", 0) != 0
            for k, (a, b) in enumerate(zip(edges, edges[1:])):
                if stack_layer and (getattr(p, "layer", 0) + k) % 2:
                    continue
                q = copy.copy(p)
                q.parameters = dict(p.parameters)
                q.value_curves = dict(p.value_curves)
                pal = list(p.color_palette)
                q.color_palette = pal[k % len(pal):] + pal[:k % len(pal)] if pal else pal
                q.start_ms, q.end_ms = a, b
                q.fade_in_ms = p.fade_in_ms if k == 0 else 0
                q.fade_out_ms = p.fade_out_ms if b == p.end_ms else 0
                out.append(q)
        group_effects[gname] = out
    return split


# ── highlights and motifs (fork) ─────────────────────────────────────────

def _spans(start: int, end: int, cut_points: list[int], min_len: int = 1200) -> list[tuple[int, int]]:
    cuts = [c for c in cut_points if start + min_len <= c <= end - min_len]
    edges = [start] + cuts + [end]
    return [(a, b) for a, b in zip(edges, edges[1:]) if b > a]


def _rot(pal: list[str], k: int) -> list[str]:
    return pal[k % len(pal):] + pal[:k % len(pal)] if pal else ["#FFFFFF"]


def _seeded(key: str) -> int:
    import hashlib
    return int(hashlib.sha1(key.encode()).hexdigest()[:8], 16)


def apply_motifs(assignments: list, props: list, beat_times: list[int], bar_times: list[int],
                 cut_points: list[int], style: HouseStyle | None, variant_library: Any = None,
                 seed: int = 0) -> dict[str, int]:
    """Highlight props per lyric line, Megatree beat pulses, arch waves.

    Writes into each assignment's group_effects. Returns counts placed.
    """
    import bisect
    from src.generator.models import EffectPlacement

    counts = {"highlight": 0, "beat_pulse": 0, "wave": 0}
    if style is None or not assignments:
        return counts
    beats = sorted(int(t) for t in beat_times)
    bars = sorted(int(t) for t in bar_times)
    names = {p.name: p for p in props}
    energies = sorted(a.section.energy_score for a in assignments)
    median = energies[len(energies) // 2]

    hl = style.highlights or {}
    hl_props = [n for n in names if style.matches(n, list(hl.get("props", []) or []))]
    hl_table = dict(hl.get("effects", {}) or {"Single Strand": 3, "Wave": 2, "On": 1.5, "Twinkle": 1,
                                                  "Marquee": 1, "Color Wash": 1})

    def pick_effect(key: str, avoid: str | None) -> str:
        items = [(e, w) for e, w in hl_table.items() if e != avoid] or list(hl_table.items())
        tot = sum(w for _, w in items); r = (_seeded(key) % 10000) / 10000 * tot
        for e, w in items:
            r -= w
            if r <= 0:
                return e
        return items[-1][0]

    def variant_params(effect: str, key: str) -> dict:
        if variant_library is None:
            return {}
        vs = sorted(variant_library.query(base_effect=effect), key=lambda v: v.name)
        return dict(vs[_seeded(key) % len(vs)].parameter_overrides) if vs else {}

    bp = style.motifs.get("beat_pulse") or {}
    wv = style.motifs.get("wave") or {}
    wave_props = sorted((p for p in props if style.matches(p.name, list(wv.get("props", []) or []))),
                        key=lambda p: (getattr(p, "norm_x", 0.0) or 0.0))

    for si, a in enumerate(assignments):
        sec = a.section; s0, s1 = int(sec.start_ms), int(sec.end_ms)
        pal = list(getattr(a.theme, "palette", []) or []) or ["#FFFFFF"]
        spans = _spans(s0, s1, cut_points)
        loud = sec.energy_score >= median

        # Highlights: one effect per lyric line, the same on every highlight prop.
        prev = None
        for k, (t0, t1) in enumerate(spans):
            if not hl_props:
                break
            eff = pick_effect(f"{seed}:{si}:{k}:hl", prev); prev = eff
            params = variant_params(eff, f"{seed}:{si}:{k}:{eff}")
            colors = _rot(pal, k)[:3]
            for n in hl_props:
                a.group_effects.setdefault(n, []).append(EffectPlacement(
                    effect_name=eff, xlights_id=eff, model_or_group=n, start_ms=t0, end_ms=t1,
                    parameters=dict(params), color_palette=list(colors),
                    fade_in_ms=150 if k == 0 else 0, fade_out_ms=150 if t1 == s1 else 0))
                counts["highlight"] += 1

        sb = [b for b in beats if s0 <= b < s1]
        # Beat pulse on loud sections (replaces the target group's own effects there).
        target = bp.get("group")
        if bp and target and loud and sb:
            a.group_effects[target] = []
            bar_set = set(bars)
            for i, b in enumerate(sb):
                nb = sb[i + 1] if i + 1 < len(sb) else min(s1, b + (sb[i] - sb[i - 1] if i else 500))
                k = max(0, bisect.bisect_right([sp[0] for sp in spans], b) - 1)
                down = any(abs(b - x) < 60 for x in bar_set)
                a.group_effects[target].append(EffectPlacement(
                    effect_name="On", xlights_id="On", model_or_group=target, start_ms=b, end_ms=nb,
                    parameters={"E_TEXTCTRL_Eff_On_Start": "100" if down else str(bp.get("offbeat", 70)),
                                "E_TEXTCTRL_Eff_On_End": "0"},
                    color_palette=[_rot(pal, k)[0]]))
                counts["beat_pulse"] += 1

        # Wave across ordered props on the other sections (replaces their group's effects).
        wgroup = wv.get("group")
        sbars = [b for b in bars if s0 <= b < s1]
        if wv and wave_props and not loud and len(sbars) >= 1:
            if wgroup:
                a.group_effects[wgroup] = []
            edges = sbars + [s1]
            for j, (b0, b1) in enumerate(zip(edges, edges[1:])):
                if b1 - b0 < 400:
                    continue
                order = wave_props if j % 2 == 0 else list(reversed(wave_props))
                step = (b1 - b0) / (len(order) + 1)
                k = max(0, bisect.bisect_right([sp[0] for sp in spans], b0) - 1)
                for i, p in enumerate(order):
                    st = int(b0 + i * step); en = min(s1, int(st + step * float(wv.get("tail_steps", 4))))
                    if en - st < 50:
                        continue
                    a.group_effects.setdefault(p.name, []).append(EffectPlacement(
                        effect_name="On", xlights_id="On", model_or_group=p.name, start_ms=st, end_ms=en,
                        parameters={"E_TEXTCTRL_Eff_On_Start": "100", "E_TEXTCTRL_Eff_On_End": "0"},
                        color_palette=[_rot(pal, k)[0]]))
                    counts["wave"] += 1
    return counts


# ── house color set (fork) ───────────────────────────────────────────────

def _hsv(hex_color: str) -> tuple[float, float, float] | None:
    import colorsys
    h = hex_color.strip().lstrip("#")
    if len(h) != 6:
        return None
    try:
        r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
    except ValueError:
        return None
    return colorsys.rgb_to_hsv(r, g, b)


def snap_color(hex_color: str, color_set: dict[str, str], warm_white: str | None = None) -> str:
    """Snap a color to the nearest house color by hue, keeping its brightness.

    Near-black stays as is. Low-saturation colors go to white (or the warm
    white entry when the original leans warm). Chromatic colors go to the
    chromatic entry with the nearest hue, scaled to the original brightness.
    """
    import colorsys
    src = _hsv(hex_color)
    if src is None or not color_set:
        return hex_color
    h, s, v = src
    if v < 0.06:
        return hex_color
    entries = {n: _hsv(c) for n, c in color_set.items()}
    entries = {n: e for n, e in entries.items() if e is not None}
    whites = [n for n, e in entries.items() if e[1] < 0.35]
    chroma = [n for n, e in entries.items() if e[1] >= 0.35]
    if s < 0.25 or not chroma:
        warm = warm_white if warm_white in entries else None
        name = warm if (warm and s >= 0.08 and (h * 360 < 70 or h * 360 > 340)) else (
            "white" if "white" in entries else (whites[0] if whites else min(entries, key=lambda n: entries[n][1])))
    else:
        def dist(n):
            d = abs(entries[n][0] - h) % 1.0
            return min(d, 1 - d)
        name = min(chroma, key=dist)
    th, ts, tv = entries[name]
    r, g, b = colorsys.hsv_to_rgb(th, ts, max(0.0, min(1.0, v)))
    return "#{:02X}{:02X}{:02X}".format(round(r * 255), round(g * 255), round(b * 255))


def apply_house_colors(all_placements: dict[str, list], style: HouseStyle | None) -> int:
    """Snap every effect color to the house color set (costumes/Faces/Pictures/Video untouched)."""
    if style is None or not style.colors.get("set"):
        return 0
    cs = dict(style.colors["set"]); warm = style.colors.get("warm_white")
    skip = set(style.colors.get("skip_effects", ["Faces", "Pictures", "Video", "Off"]))
    cache: dict[str, str] = {}
    n = 0
    for placements in all_placements.values():
        for p in placements:
            if p.effect_name in skip or getattr(p, "submodel", None):
                continue
            new = []
            for c in p.color_palette:
                if c not in cache:
                    cache[c] = snap_color(c, cs, warm)
                new.append(cache[c])
            if new != p.color_palette:
                p.color_palette = new; n += 1
            if p.sparkle_color:
                p.sparkle_color = cache.setdefault(p.sparkle_color, snap_color(p.sparkle_color, cs, warm))
    return n


def whole_song_faces(vocal_effects: dict[str, list], style: HouseStyle | None, duration_ms: int) -> int:
    """Costume "face": {"whole_song": true, "fade_ms": N}: one always-on Faces effect per prop.

    Replaces the per-vocal-region Faces placements with a single effect from
    0 to the end of the song (same face definition and timing track), with
    "suppress when not singing" off and a fade in/out at the song edges only.
    """
    import copy
    if style is None:
        return 0
    n = 0
    for model, spec in style.costumes.items():
        face = spec.get("face") or {}
        if not face.get("whole_song"):
            continue
        ps = vocal_effects.get(model) or []
        faces = [p for p in ps if p.effect_name == "Faces"]
        if not faces:
            continue
        q = copy.copy(faces[0])
        q.parameters = dict(faces[0].parameters)
        q.parameters["E_CHECKBOX_Faces_SuppressWhenNotSinging"] = "0"
        q.parameters["E_CHECKBOX_Faces_Fade"] = "0"
        q.start_ms, q.end_ms = 0, int(duration_ms)
        fade = int(face.get("fade_ms", 2000))
        q.fade_in_ms, q.fade_out_ms = fade, fade
        vocal_effects[model] = [p for p in ps if p.effect_name != "Faces"] + [q]
        n += 1
    return n


def limit_pictures(picture_effects: dict[str, list], groups: list, style: HouseStyle | None) -> dict[str, list]:
    """Keep Pictures only on targets whose props match style.pictures_on (target = prop or group)."""
    if style is None or not style.pictures_on:
        return picture_effects
    members = {g.name: list(g.members) for g in groups}
    keep = {}
    for target, ps in picture_effects.items():
        names = members.get(target, [target])
        if any(style.matches(n, style.pictures_on) for n in names):
            keep[target] = ps
    return keep


def strip_media_only(all_placements: dict[str, list], groups: list, style: HouseStyle | None) -> int:
    """On elements whose props are all media-only (e.g. the panel), keep only media effects.

    Lyrics Text, Pictures and Video stay (configurable via media_only.keep);
    background/theme/accent effects are removed. Returns placements removed.
    """
    if style is None or not style.media_only.get("props"):
        return 0
    pats = list(style.media_only["props"])
    keep = set(style.media_only.get("keep", ["Text", "Pictures", "Video"]))
    members = {g.name: list(g.members) for g in groups or []}
    removed = 0
    for name in list(all_placements):
        props = members.get(name, [name])
        if props and all(style.matches(m, pats) for m in props):
            before = len(all_placements[name])
            all_placements[name] = [p for p in all_placements[name] if p.effect_name in keep]
            removed += before - len(all_placements[name])
            if not all_placements[name]:
                del all_placements[name]
    return removed
