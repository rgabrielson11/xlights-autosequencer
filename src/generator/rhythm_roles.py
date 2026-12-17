"""Role-based effect timing, derived from a study of pro xLights sequences (Dec 2026).

Pro sequences give every effect a musical job, and the job decides both what the
effect starts on and how long it lasts:

- punch    (Shockwave, Strobe, Fireworks, Lightning): on kick hits, ~1 beat
- backbeat (Morph, Curtain, Fan): on snare hits, ~2 beats
- chase    (Single Strand, Marquee, Meteors, Bars, Circles): on beats, 1+ beats, back to back
- texture  (Spirals, Galaxy, Pinwheel, Ripple, Wave, ...): on bar lines, 1-4 bars, back to back

A song-level *style* sets the density (how many kicks a punch uses, how long chases and
textures run), and each section's energy shifts it one step sparser or denser, so quiet
sections really are quieter (the pro sequences run 2-6x denser in choruses than in verses).

Styles: busy, instrument, texture, minimal (auto-picked from tempo and drum density).
Env: XLIGHT_RHYTHM_ROLES=off disables the module; XLIGHT_RHYTHM_STYLE forces a style.
Analysis notes: analysis/pro_sequences/FINDINGS.md in the appdata folder.
"""
from __future__ import annotations

import bisect
import logging
import os
from dataclasses import dataclass
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)

ROLE_OF: dict[str, str] = {}
for _n in ("Shockwave", "Strobe", "Fireworks", "Lightning"):
    ROLE_OF[_n] = "punch"
for _n in ("Morph", "Curtain", "Fan"):
    ROLE_OF[_n] = "backbeat"
for _n in ("Single Strand", "SingleStrand", "Marquee", "Meteors", "Bars", "Circles"):
    ROLE_OF[_n] = "chase"
for _n in ("Spirals", "Galaxy", "Pinwheel", "Ripple", "Wave", "Plasma", "Garlands", "Snowflakes",
           "Twinkle", "Shimmer", "Butterfly", "Warp", "Kaleidoscope", "Fire", "Liquid", "Tendril",
           "Tree", "Shape", "Shader"):
    ROLE_OF[_n] = "texture"

STYLES = ("minimal", "texture", "instrument", "busy")  # sparse -> dense


@dataclass(frozen=True)
class StyleProfile:
    name: str
    punch_min_gap_beats: float   # minimum spacing between punches on one group
    punch_downbeat_only: bool    # punches only on kicks that fall on bar lines
    backbeat_min_gap_beats: float
    backbeat_len_beats: float
    chase_step_beats: float      # length of each chase segment
    texture_bars: int            # length of each texture segment


PROFILES: dict[str, StyleProfile] = {
    # sparse -> dense must stay monotonic: each step down spaces punches
    # further apart and lengthens chases/textures.
    "busy":       StyleProfile("busy", 0.5, False, 2.0, 2.0, 1.0, 1),
    "instrument": StyleProfile("instrument", 1.0, False, 2.0, 1.5, 1.0, 2),
    "texture":    StyleProfile("texture", 2.0, False, 4.0, 2.0, 2.0, 2),
    "minimal":    StyleProfile("minimal", 4.0, True, 8.0, 2.0, 4.0, 4),
}


def enabled() -> bool:
    return os.environ.get("XLIGHT_RHYTHM_ROLES", "on").strip().lower() not in ("0", "off", "false", "no")


def role_for(effect_name: str) -> Optional[str]:
    return ROLE_OF.get(effect_name)


def _times(marks) -> list[int]:
    return sorted(int(m.time_ms) for m in (marks or []))


def _beat_period(hierarchy) -> float:
    beats = _times(getattr(getattr(hierarchy, "beats", None), "marks", None))
    if len(beats) > 8:
        gaps = sorted(b - a for a, b in zip(beats, beats[1:]))
        return float(gaps[len(gaps) // 2])
    bpm = float(getattr(hierarchy, "estimated_bpm", 0) or 120.0)
    return 60000.0 / bpm


_STYLE_CACHE: dict[str, str] = {}


def song_style(hierarchy) -> str:
    """Pick the song's style: env override, else from tempo and drum density."""
    forced = os.environ.get("XLIGHT_RHYTHM_STYLE", "auto").strip().lower()
    if forced in PROFILES:
        return forced
    key = str(getattr(hierarchy, "source_hash", "") or id(hierarchy))
    if key in _STYLE_CACHE:
        return _STYLE_CACHE[key]
    bpm = float(getattr(hierarchy, "estimated_bpm", 0) or 120.0)
    dur_ms = max(1, int(getattr(hierarchy, "duration_ms", 0) or 1))
    n_beats = max(1.0, dur_ms / _beat_period(hierarchy))
    kicks = len(getattr(hierarchy, "kick_hits", []) or [])
    snares = len(getattr(hierarchy, "snare_hits", []) or [])
    drum_density = (kicks + snares) / n_beats   # drum hits per beat
    if drum_density < 0.25:
        style = "minimal" if bpm < 85 else "texture"
    elif drum_density < 0.6 or bpm < 90:
        style = "texture" if bpm < 90 else "instrument"
    elif bpm >= 118:
        style = "busy"
    else:
        style = "instrument"
    logger.info("rhythm_roles: style=%s (bpm %.0f, drum hits/beat %.2f)", style, bpm, drum_density)
    _STYLE_CACHE[key] = style
    return style


_SECTION_SHIFT: dict[tuple[str, int], int] = {}


def _hkey(hierarchy) -> str:
    return str(getattr(hierarchy, "source_hash", "") or id(hierarchy))


def set_section_shifts(hierarchy, sections) -> dict[int, int]:
    """Rank sections against the song's own median energy (absolute scores
    saturate near 100 on many songs): well below -> 1-2 steps sparser,
    well above -> 1 step denser. Returns {section start_ms: shift}."""
    es = sorted(int(getattr(s, "energy_score", 50)) for s in sections)
    if not es:
        return {}
    med = es[len(es) // 2]
    out = {}
    for s in sections:
        e = int(getattr(s, "energy_score", 50))
        shift = -2 if e <= med - 50 else -1 if e <= med - 15 else 1 if e >= med + 15 else 0
        _SECTION_SHIFT[(_hkey(hierarchy), int(s.start_ms))] = shift
        out[int(s.start_ms)] = shift
    return out


def section_profile(hierarchy, energy_score: int, section_start: Optional[int] = None) -> StyleProfile:
    """Song style shifted sparser for quiet sections and denser for loud ones."""
    i = STYLES.index(song_style(hierarchy))
    shift = _SECTION_SHIFT.get((_hkey(hierarchy), int(section_start))) if section_start is not None else None
    if shift is None:
        shift = -1 if energy_score < 35 else 1 if energy_score >= 75 else 0
    return PROFILES[STYLES[max(0, min(len(STYLES) - 1, i + shift))]]


def _beats_with_position(hierarchy, positions: set[str]) -> list[int]:
    marks = getattr(getattr(hierarchy, "beats", None), "marks", None) or []
    return sorted(int(m.time_ms) for m in marks if (getattr(m, "label", None) or "") in positions)


def _thin(times: list[int], min_gap: float) -> list[int]:
    out: list[int] = []
    for t in times:
        if not out or t - out[-1] >= min_gap:
            out.append(t)
    return out


def _in(times: list[int], a: int, b: int) -> list[int]:
    return times[bisect.bisect_left(times, a):bisect.bisect_left(times, b)]


def _near_any(t: int, ref: list[int], tol: int) -> bool:
    i = bisect.bisect_left(ref, t)
    return any(0 <= j < len(ref) and abs(ref[j] - t) <= tol for j in (i - 1, i))


def plan_spans(role: str, hierarchy, start_ms: int, end_ms: int, energy_score: int,
               section_start: Optional[int] = None) -> Optional[list[tuple[int, int]]]:
    """Return [(start, end)] spans for one group in one section, or None to fall back."""
    prof = section_profile(hierarchy, energy_score, start_ms if section_start is None else section_start)
    beat = _beat_period(hierarchy)
    bars = _times(getattr(getattr(hierarchy, "bars", None), "marks", None))
    beats = _times(getattr(getattr(hierarchy, "beats", None), "marks", None))
    if not beats:
        return None

    if role in ("punch", "backbeat"):
        if role == "punch":
            src = _times(getattr(hierarchy, "kick_hits", None)) or _beats_with_position(hierarchy, {"1", "3"})
            gap, length = prof.punch_min_gap_beats, 1.0
        else:
            src = _times(getattr(hierarchy, "snare_hits", None)) or _beats_with_position(hierarchy, {"2", "4"})
            gap, length = prof.backbeat_min_gap_beats, prof.backbeat_len_beats
        hits = _in(src, start_ms, end_ms)
        if role == "punch" and prof.punch_downbeat_only and bars:
            hits = [t for t in hits if _near_any(t, bars, int(beat * 0.25))] or _in(bars, start_ms, end_ms)[:1]
        hits = _thin(hits, gap * beat * 0.9)
        if not hits:   # section has no drums at all: one accent on the section's first bar line
            first = _in(bars, start_ms, end_ms)[:1] or [start_ms]
            hits = first
        spans = []
        for i, t in enumerate(hits):
            nxt = hits[i + 1] if i + 1 < len(hits) else end_ms
            e = int(min(t + length * beat, nxt, end_ms))
            if e - t >= 150:
                spans.append((t, e))
        return spans or None

    if role == "chase":
        step = prof.chase_step_beats * beat
    elif role == "texture":
        if len(bars) < 2:
            return None
        step = prof.texture_bars * (sum(b - a for a, b in zip(bars, bars[1:])) / (len(bars) - 1))
    else:
        return None
    grid = beats if role == "chase" else bars
    # back-to-back segments starting on the grid, each about `step` long
    pts = [start_ms]
    nxt_target = start_ms + step
    for t in _in(grid, start_ms + 1, end_ms):
        if t >= nxt_target - beat * 0.25:
            pts.append(t)
            nxt_target = t + step
    if end_ms - pts[-1] < step * 0.4 and len(pts) > 1:
        pts.pop()   # merge a tiny tail into the previous segment
    spans = [(a, b) for a, b in zip(pts, pts[1:] + [end_ms]) if b - a >= 150]
    return spans or None


def place(role: str, effect_def, group_name: str, section, hierarchy, params: dict[str, Any],
          palette: list[str], blend_mode: str, make_placement: Callable[..., Any],
          align: Callable[[int], int] = lambda t: t, direction_cycle: dict | None = None,
          ) -> Optional[list]:
    spans = plan_spans(role, hierarchy, int(section.start_ms), int(section.end_ms), int(section.energy_score))
    if spans is None:
        return None
    out = []
    for i, (a, b) in enumerate(spans):
        a2, b2 = align(a), align(b)
        if b2 <= a2:
            continue
        dtype = "beat" if role in ("punch", "backbeat", "chase") else "bar"
        out.append(make_placement(effect_def, group_name, a2, b2, params, palette, blend_mode, dtype,
                                  instance_index=i, direction_cycle=direction_cycle))
    return out or None


# ---------------------------------------------------------------------------
# Final pass: re-time back-to-back filler runs left by other placement paths
# (recipe secondary layers, radial chases, composites). A "run" is 3+ placements
# of the same effect on the same group and layer, each starting where the
# previous one ended. Isolated accents (emphasis, impact, drum hits) are left alone.
# ---------------------------------------------------------------------------
_RUN_GAP_MS = 60
_MIN_RUN = 3


def _runs(placements: list) -> list[list]:
    by_key: dict[tuple, list] = {}
    for p in placements:
        by_key.setdefault((p.effect_name, getattr(p, "layer", 0)), []).append(p)
    runs = []
    for ps in by_key.values():
        ps.sort(key=lambda p: p.start_ms)
        cur = [ps[0]]
        for p in ps[1:]:
            if 0 <= p.start_ms - cur[-1].end_ms <= _RUN_GAP_MS:
                cur.append(p)
            else:
                runs.append(cur)
                cur = [p]
        runs.append(cur)
    return [r for r in runs if len(r) >= _MIN_RUN]


def reshape_group_effects(group_effects: dict[str, list], hierarchy, section) -> int:
    """Rebuild filler runs to role timing in place. Returns the number of runs rebuilt."""
    import copy
    from src.generator.models import frame_align
    changed = 0
    for gname, placements in group_effects.items():
        if not placements:
            continue
        for run in _runs(placements):
            role = role_for(run[0].effect_name)
            if role is None:
                continue
            a0, b0 = run[0].start_ms, run[-1].end_ms
            spans = plan_spans(role, hierarchy, a0, b0, int(getattr(section, "energy_score", 50)),
                               section_start=int(section.start_ms))
            if not spans:
                continue
            starts = [p.start_ms for p in run]
            new = []
            for k, (a, b) in enumerate(spans):
                a2, b2 = frame_align(a), frame_align(b)
                if b2 <= a2:
                    continue
                # template: the run member playing at this moment (keeps its params,
                # palette, direction); punches cycle through members for variety
                if role == "punch":
                    tpl = run[k % len(run)]
                else:
                    tpl = run[max(0, bisect.bisect_right(starts, a2) - 1)]
                q = copy.copy(tpl)
                q.parameters = dict(tpl.parameters)
                q.start_ms, q.end_ms = a2, b2
                lim = int((b2 - a2) * 0.2)
                q.fade_in_ms = min(getattr(tpl, "fade_in_ms", 0) or 0, lim)
                q.fade_out_ms = min(getattr(tpl, "fade_out_ms", 0) or 0, lim)
                new.append(q)
            if not new:
                continue
            ids = {id(p) for p in run}
            placements[:] = [p for p in placements if id(p) not in ids] + new
            changed += 1
        placements.sort(key=lambda p: p.start_ms)
    return changed
