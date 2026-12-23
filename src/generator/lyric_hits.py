"""Whole-house hits on lyric hooks, drops and driving beats (fork addition).

Three treatments, all white on one whole-house group:

* shout -- a hook word over a thin backing: a beat of black, a double
  lightning flash, then a blast outward in the song's colors.
* hook -- a hook word while the drums drive: a flash on the word, then white
  on the next beats against black.
* drive -- white on the beat through the loudest driving sections. A drop
  (drums returning after a quiet stretch) opens with a bar of black behind it.

Hook words come from the title, the song style (song_style.py) and a short
impact list. Level "light" only flashes; "full" alternates 8 beats white, 8
beats off in drive sections; "heavy" keeps white on every beat. No more than
MAX_FLASHES_PER_SEC flashes ever start within one second.

``<stem>_style.json`` can carry exact times (ms): "shouts", "hooks", "builds"
(rising hits), "drives" ([start, end] pairs). A list given there replaces the
detected one.
"""
from __future__ import annotations

import logging
import re
from bisect import bisect_left
from dataclasses import dataclass, field, replace
from typing import Any, Optional

from src.generator.models import EffectPlacement, frame_align

logger = logging.getLogger(__name__)

IMPACT_WORDS = {"thunder", "lightning", "boom", "bang", "explode", "explosion", "firework", "fireworks", "blast"}
_FILLER = set("a an the and or of to in on it its is im i you your my me we us be do dont cant wont got gotta "
              "get let this that for with mr up no not yeah oh ah hey one".split())
MIN_HOOK_GAP_MS = 1500
SPREAD_HOOK_GAP_MS = 3500      # used when a hook repeats too often
MAX_HOOKS_PER_MIN = 9
MAX_FLASHES_PER_SEC = 3
MAX_DROPS = 4
SNAP_MS = 35                   # beats now come from a fitted grid; only fine-tune to the drum hit


@dataclass
class HitPlan:
    shouts: list[int] = field(default_factory=list)
    hooks: list[int] = field(default_factory=list)
    builds: list[int] = field(default_factory=list)
    drops: list[int] = field(default_factory=list)
    drives: list[tuple[int, int]] = field(default_factory=list)
    ends: list[int] = field(default_factory=list)

    def clear(self, a: int, z: int) -> None:
        """Drop everything in [a, z) (a staged build plays there)."""
        for k in ("shouts", "hooks", "builds", "drops"):
            setattr(self, k, [x for x in getattr(self, k) if not a <= x < z])
        self.drops = [x for x in self.drops if abs(x - z) > 1500]      # the landing covers it
        keep = []
        for x, y in self.drives:
            keep += [(p, q) for p, q in ((x, min(y, a)), (max(x, z), y)) if q - p > 1000]
        self.drives = keep


def _n(s: Any) -> str:
    n = re.sub(r"[^a-z0-9]", "", str(s).lower())
    return "mr" if n == "mister" else n


def _title_tokens(title: str) -> list[str]:
    t = re.sub(r"\(.*?\)|\[.*?\]|\bfeat\b.*|\bft\b.*", " ", title, flags=re.I)
    return [x for x in (_n(w) for w in t.split()) if x]


def find_hooks(words: list[dict], title: str, extra: Optional[list[str]] = None) -> list[int]:
    """Start times of hook words: title phrase, title stems, extra and impact words."""
    labels = [_n(w.get("label", "")) for w in words]
    title_toks = _title_tokens(title)
    found: set[int] = set()      # title phrase, title stems, impact words
    more: set[int] = set()       # words the song style asked for
    key = [i for i, t in enumerate(title_toks) if t not in _FILLER]
    if title_toks and key:
        n = len(title_toks)
        for i in range(len(labels) - n + 1):
            if labels[i:i + n] == title_toks:
                found.add(i + key[-1])     # the phrase lands on its last real word
    singles = set(IMPACT_WORDS)
    asked = {_n(x) for x in extra or [] if _n(x) not in _FILLER}
    if len(title_toks) == 1:
        singles.add(title_toks[0])
    for i, lab in enumerate(labels):
        if lab in singles or any(len(lab) >= 5 and t != lab and t.startswith(lab) for t in title_toks):
            found.add(i)
        elif lab in asked:
            more.add(i)
    at = lambda ids: sorted(int(words[i]["start_ms"]) for i in ids)
    dur_min = max(0.5, (int(words[-1]["end_ms"]) if words else 0) / 60000)
    out = _spaced(at(found), MIN_HOOK_GAP_MS)
    if len(out) > MAX_HOOKS_PER_MIN * dur_min:
        out = _spaced(at(found), SPREAD_HOOK_GAP_MS)
    # Requested words fill the space the title leaves, up to the same cap.
    for t in at(more):
        if len(out) >= MAX_HOOKS_PER_MIN * dur_min:
            break
        if all(abs(t - o) >= SPREAD_HOOK_GAP_MS for o in out):
            out.append(t)
    return sorted(out)


def _spaced(times: list[int], gap: int) -> list[int]:
    out: list[int] = []
    for t in times:
        if not out or t - out[-1] >= gap:
            out.append(t)
    return out


def _count(ts: list[int], a: int, b: int) -> int:
    return bisect_left(ts, b) - bisect_left(ts, a)


def _snap(t: int, marks: list[int], r: int) -> int:
    i = bisect_left(marks, t)
    near = [m for m in marks[max(0, i - 1):i + 1] if abs(m - t) <= r]
    return min(near, key=lambda m: abs(m - t)) if near else t


def build_hit_plan(words: Optional[list[dict]], title: str, sections: list, beats: list[int], drums: list[int],
                   vocal_onsets: list[int], ending_punches: list[int], duration_ms: int,
                   style: Optional[dict] = None, drum_curve=None) -> HitPlan:
    """sections need label/start_ms/end_ms/energy_score."""
    style = style or {}
    level = style.get("hits", "light")
    p = HitPlan(ends=[t for t in ending_punches if t < duration_ms - 300][-3:])
    beats, drums = sorted(beats), sorted(drums)
    period = sorted(b - a for a, b in zip(beats, beats[1:]))[len(beats) // 2 - 1] if len(beats) > 2 else 500

    level_of = sorted(drum_curve.values)[int(len(drum_curve.values) * 0.75)] if drum_curve and drum_curve.values else 0

    def driving(t: int, span_beats: int = 8) -> bool:
        if level_of > 3:                       # drum loudness beats counting detected hits
            f = drum_curve.fps
            v = drum_curve.values[int(t * f / 1000):int((t + span_beats * period) * f / 1000)]
            return bool(v) and sum(v) / len(v) >= 0.55 * level_of
        return _count(drums, t, t + span_beats * period) >= span_beats * 0.6

    # A drop: 8+ driven beats right after 8 thin ones.
    if level != "light":
        for t in beats:
            before = _count(drums, t - 8 * period, t - period // 4)
            if t > 8000 and t < duration_ms - 10000 and (
                    before <= 2 and _count(drums, t - 90, t + 90) and _count(drums, t - 90, t + 8 * period) >= 6):
                if not p.drops or t - p.drops[-1] > 20000:
                    p.drops.append(t)
        p.drops = p.drops[:MAX_DROPS]

        loud = [s for s in sections if s.end_ms - s.start_ms >= 4000]
        scores = sorted(s.energy_score for s in loud)
        cut = max(60, scores[int(len(scores) * 0.6)]) if scores else 60
        budget = int(duration_ms * (0.45 if level == "heavy" else 0.35))
        wins = [(s.energy_score + (15 if "chorus" == s.label else 0), s.start_ms, s.end_ms) for s in loud
                if s.energy_score >= cut and driving(s.start_ms + period, 12)]
        wins += [(120, t, t + 16 * period) for t in p.drops]
        for _, a, b in sorted(wins, reverse=True):
            if b - a <= budget:
                p.drives.append((a, b))
                budget -= b - a
        p.drives = _merge(p.drives)

    for t in find_hooks(words or [], title, style.get("hook_words")):
        t = _snap(t, vocal_onsets, 120)
        if t > duration_ms - 1500:
            continue
        (p.hooks if driving(t) else p.shouts).append(t)

    for k in ("shouts", "hooks", "builds"):
        if style.get(k) is not None:
            setattr(p, k, [int(x) for x in style[k]])
    if style.get("drives") is not None:
        p.drives = [(int(a), int(b)) for a, b in style["drives"]]
        p.drops = []
    return p


def _merge(spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    out: list[list[int]] = []
    for a, b in sorted(spans):
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [(a, b) for a, b in out]


def _next_beat(beats: list[int], t: int, default: int) -> int:
    """The house comes back on a beat, not partway through one."""
    i = bisect_left(beats, t)
    return beats[i] if i < len(beats) and beats[i] - t <= 900 else default


def render_hits(p: HitPlan, beats: list[int], drums: list[int], group: str, colors: list[str],
                level: str = "full", white: bool = False) -> tuple[list[EffectPlacement], list[tuple[int, int]]]:
    """(placements on ``group``, spans where the rest of the house goes dark)."""
    beats, drums = sorted(beats), sorted(drums)
    ev: list[tuple[int, int, int, str, int, int]] = []   # priority, start, end, kind, from, to
    dark: list[tuple[int, int]] = []
    light = level == "light"
    for h in p.shouts:
        if not light:
            dark.append((h - 400, _next_beat(beats, h + 750, h + 900)))
        ev += [(0, h, h + 100, "on", 100, 100), (0, h + 150, h + 350, "on", 100, 30), (0, h + 350, h + 900, "blast", 0, 0)]
    prev = -10**9
    for h in p.hooks:
        ev.append((0, h, h + 125, "on", 100, 100 if not light else 40))
        if not light:
            nxt = [b for b in beats if b > h + 200][:4]
            if h - prev > 2000:
                dark.append((h - 425, h))
            if nxt:
                dark.append((h, _next_beat(beats, nxt[-1] + 225, nxt[-1] + 225)))
                ev += [(1, _snap(b, drums, SNAP_MS), 0, "beat", 100, 30) for b in nxt]
        prev = h
    for t in p.drops:
        i = bisect_left(beats, t)
        lead = beats[i - 1] if i else t - 450
        dark.append((lead, beats[min(i + 8, len(beats) - 1)]))
    runs: list[list[int]] = []                 # each run of build hits rises on its own
    for t in sorted(p.builds):
        if runs and t - runs[-1][-1] <= 2500:
            runs[-1].append(t)
        else:
            runs.append([t])
    for run in runs:
        for i, t in enumerate(run):
            ev.append((1, t, t + 275, "on", 35 + int(65 * i / max(1, len(run) - 1)), 0))
    for a, b in p.drives:
        inside = [x for x in beats if a - 40 <= x < b]
        for i, x in enumerate(inside):
            if level == "heavy" or (i // 8) % 2 == 0:
                ev.append((2, _snap(x, drums, SNAP_MS), 0, "beat", 100, 30))
    for t in p.ends:
        ev.append((0, t, t + 700, "on", 100, 0))

    # Flash-rate limit: keep higher-priority flashes, drop ones that crowd them.
    starts: list[int] = []
    kept = []
    for e in sorted(ev, key=lambda e: (e[0], e[1])):
        s = e[1]
        if e[3] != "blast":
            if any(abs(s - o) < (125 if e[0] == 0 else 250) for o in starts):
                continue
            near = sorted([o for o in starts if abs(o - s) < 1000] + [s])
            if any(near[i + MAX_FLASHES_PER_SEC] - near[i] < 1000 for i in range(len(near) - MAX_FLASHES_PER_SEC)):
                continue
            starts.append(s)
        kept.append(e)

    out: list[EffectPlacement] = []
    kept.sort(key=lambda e: e[1])
    # Hits wear the song's colors, one per bar; ``white`` keeps them all white.
    song = [c for c in colors if c.upper() not in ("#FFFFFF", "#FFE2B0")]
    if white or not song:
        song = ["#FFFFFF"]
    pop = [c for c in colors if c.upper() != "#FFFFFF"][:1]
    for i, (_, s, e, kind, u, v) in enumerate(kept):
        e = s + 225 if kind == "beat" else e
        if i + 1 < len(kept):
            e = min(e, kept[i + 1][1])
        color = song[(bisect_left(beats, s + 60) - 1) // 4 % len(song)]
        s, e = frame_align(max(0, s)), frame_align(e)
        if e - s < 50:
            continue
        if kind == "blast":
            out.append(EffectPlacement("Shockwave", "Shockwave", group, s, e, parameters={
                "E_SLIDER_Shockwave_Accel": "5", "E_SLIDER_Shockwave_CenterX": "50", "E_SLIDER_Shockwave_CenterY": "50",
                "E_SLIDER_Shockwave_Start_Radius": "1", "E_SLIDER_Shockwave_End_Radius": "150",
                "E_SLIDER_Shockwave_Start_Width": "20", "E_SLIDER_Shockwave_End_Width": "60",
                "T_CHOICE_LayerMethod": "Max"}, color_palette=(["#FFFFFF"] + pop) if song == ["#FFFFFF"] else [color, "#FFFFFF"], buffer_style_override="Per Preview"))
        else:
            out.append(EffectPlacement("On", "On", group, s, e, parameters={
                "E_TEXTCTRL_Eff_On_Start": str(u), "E_TEXTCTRL_Eff_On_End": str(v), "T_CHOICE_LayerMethod": "Max",
                "T_SLIDER_EffectLayerMix": "0"}, color_palette=[color], buffer_style_override="Default"))
    return out, _merge([(frame_align(max(0, a)), frame_align(b)) for a, b in dark if b > a])


def black_out(all_placements: dict[str, list[EffectPlacement]], dark: list[tuple[int, int]], keep, ease_ms: int = 0) -> int:
    """Cut every effect out of the dark spans, except on groups where keep(name).

    Held effects ease back in over ``ease_ms`` after a dark span.
    """
    n = 0
    if not dark:
        return 0
    for name, ps in all_placements.items():
        if keep(name):
            continue
        new: list[EffectPlacement] = []
        for p in ps:
            # The whole-song fade in/out is a Min-blend On; leave it alone.
            if name == "01_BASE_All_FADES" and p.parameters.get("T_CHOICE_LayerMethod") == "Min" and p.end_ms - p.start_ms > 1600:
                new.append(p)
                continue
            segs = [(p.start_ms, p.end_ms)]
            for a, b in dark:
                if b <= p.start_ms or a >= p.end_ms:
                    continue
                segs = [x for s, e in segs for x in ([(s, e)] if e <= a or s >= b else [(s, min(e, a)), (max(s, b), e)])]
            if segs == [(p.start_ms, p.end_ms)]:
                new.append(p)
                continue
            n += 1
            for s, e in segs:
                if e - s >= 100:
                    q = replace(p)
                    q.start_ms, q.end_ms = s, e     # after replace(): it would re-round uncut edges
                    if s > p.start_ms:
                        soft = e - s >= 1200 and p.effect_name not in ("Off", "Faces", "Pictures", "Video", "Text")
                        q.fade_in_ms = min(ease_ms, (e - s) // 3) if soft else 0
                    if e < p.end_ms:
                        q.fade_out_ms = 0
                    new.append(q)
        all_placements[name] = new
    return n
