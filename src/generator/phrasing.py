"""Change points that follow the singing, and soft changes between them (fork addition).

1. sung_lines: when each lyric line is really sung. Downloaded line times run
   up to a second early, so changes meant for a line used to land on the last
   words of the one before.
2. align_sections: section boundaries move to a line start (never mid-line)
   and onto the beat.
3. soften: effects that hold and then change cross-fade over a beat or two,
   except at the song's big moments, which stay sharp.
"""
from __future__ import annotations

import logging
import re
from bisect import bisect_left
from dataclasses import replace
from typing import Iterable, Optional

from src.generator.models import EffectPlacement, frame_align

logger = logging.getLogger(__name__)

HOLD_MS = 1200            # shorter effects are rhythm, not "looks"; leave them crisp
FADE_MAX_MS = 1000
ENERGY_JUMP = 30          # section energy change (0-100) that counts as a big moment
_NO_FADE = {"Faces", "Pictures", "Video", "Text", "Off"}


def _n(s) -> str:
    return re.sub(r"[^a-z0-9]", "", str(s).lower())


def sung_lines(lyrics: Optional[list[dict]], words: Optional[list[dict]]) -> list[tuple[int, int]]:
    """(first word start, last word start) per lyric line, in time order."""
    ws = sorted(words or [], key=lambda w: w["start_ms"])
    if not ws:
        return []
    out: list[tuple[int, int]] = []
    counts = [len([t for t in re.split(r"[\s\-–—]+", line.get("text") or "") if _n(t)]) for line in lyrics or []]
    if lyrics and abs(sum(counts) - len(ws)) <= max(2, 0.02 * len(ws)):
        k = 0                                   # words were aligned from this very text
        for c in counts:
            if c and k < len(ws):
                chunk = ws[k:k + c]
                out.append((int(chunk[0]["start_ms"]), int(chunk[-1]["start_ms"])))
            k += c
    elif lyrics:
        ts = sorted(int(x["t_ms"]) for x in lyrics if (x.get("text") or "").strip())
        for a, b in zip(ts, ts[1:] + [10**9]):
            chunk = [w for w in ws if a - 200 <= w["start_ms"] < b - 200]
            if chunk:
                out.append((int(chunk[0]["start_ms"]), int(chunk[-1]["start_ms"])))
    else:                                       # no text lines: split at breaths
        cur = [ws[0]]
        for a, b in zip(ws, ws[1:]):
            gap = b["start_ms"] - a["end_ms"]
            comma = str(a.get("label") or "").rstrip().endswith((",", ".", "!", "?", ";"))
            if gap > 500 or (len(cur) >= 4 and (comma or gap > 300)):
                out.append((int(cur[0]["start_ms"]), int(cur[-1]["start_ms"])))
                cur = []
            cur.append(b)
        out.append((int(cur[0]["start_ms"]), int(cur[-1]["start_ms"])))
    return sorted(out)


def nearest(marks: list[int], t: float) -> int:
    i = bisect_left(marks, t)
    c = marks[max(0, i - 1):i + 1]
    return min(c, key=lambda m: abs(m - t)) if c else int(t)


def inside_line(t: int, lines: list[tuple[int, int]], lead: int = 300) -> Optional[int]:
    """Index of the line being sung at t (its first moments don't count)."""
    for i, (a, b) in enumerate(lines):
        if a + lead < t <= b + 50:
            return i
    return None


def _line_beat(start: int, beats: list[int], period: int) -> int:
    """Beat for a line start: the nearest, but never more than 300 ms into the line."""
    b = nearest(beats, start)
    if b > start + 300:
        b -= period
    return b


def align_time(t: int, lines: list[tuple[int, int]], beats: list[int], period: int) -> list[int]:
    """Candidate positions for a change near t, best first."""
    i = inside_line(t, lines)
    if i is None:
        close = [a for a, _ in lines if abs(a - t) <= 1.5 * period]
        if close:
            t = _line_beat(min(close, key=lambda a: abs(a - t)), beats, period)
        return [nearest(beats, t)]
    c = [_line_beat(lines[i][0], beats, period)]
    if i + 1 < len(lines):
        c.append(_line_beat(lines[i + 1][0], beats, period))
    return sorted(c, key=lambda x: abs(x - t))


def beat_period(beats: list[int]) -> int:
    g = sorted(b - a for a, b in zip(beats, beats[1:]))
    return g[len(g) // 2] if g else 500


def align_sections(sections: list, lines: list[tuple[int, int]], beats: list[int]) -> int:
    """Move section boundaries (SectionEnergy start_ms/end_ms) in place."""
    if len(sections) < 2 or len(beats) < 4:
        return 0
    period, moved = beat_period(beats), 0
    for i in range(1, len(sections)):
        t = int(sections[i].start_ms)
        lo, hi = sections[i - 1].start_ms + 2 * period, sections[i].end_ms - 2 * period
        ok = [x for x in align_time(t, lines, beats, period) if lo <= x <= hi and abs(x - t) <= 9 * period]
        new = ok[0] if ok else nearest(beats, t)
        if not sections[i - 1].start_ms < new < sections[i].end_ms:
            continue
        moved += new != t
        sections[i].start_ms = sections[i - 1].end_ms = new
    return moved


def sharp_points(sections: Iterable, dark: Iterable[tuple[int, int]], drums: list[int], extra: Iterable[int] = ()) -> list[int]:
    """Moments that should hit hard instead of fading."""
    pts = [int(x) for x in extra] + [int(t) for span in dark for t in span]
    secs = list(sections)
    d = sorted(drums)
    count = lambda a, b: bisect_left(d, b) - bisect_left(d, a)
    for a, b in zip(secs, secs[1:]):
        t = int(b.start_ms)
        before, after = count(t - 4000, t - 100), count(t - 100, t + 4000)
        if abs(b.energy_score - a.energy_score) >= ENERGY_JUMP or max(before, after) >= 6 and (
                after >= 2.5 * max(1, before) or before >= 2.5 * max(1, after)):
            pts.append(t)
    return sorted(set(pts))


def settle(all_placements: dict[str, list[EffectPlacement]], lines: list[tuple[int, int]],
           beats: list[int], sharp: list[int], skip) -> int:
    """Held effects that hand over mid-line do it at a line start instead.

    The hand-over moves to the nearer end of the line; if that would leave
    either effect too short, the first simply holds through the second.
    """
    if not lines or len(beats) < 4:
        return 0
    period, n = beat_period(beats), 0
    for name, ps in all_placements.items():
        if skip(name):
            continue
        rows: dict[tuple, list[EffectPlacement]] = {}
        for p in ps:
            rows.setdefault((p.submodel or "", p.layer), []).append(p)
        out: list[EffectPlacement] = []
        for row in rows.values():
            row = sorted(row, key=lambda p: p.start_ms)
            kept = [row[0]]
            for p in row[1:]:
                q, t = kept[-1], p.start_ms
                held = min(p.end_ms - t, q.end_ms - q.start_ms) >= HOLD_MS and not {p.effect_name, q.effect_name} & (_NO_FADE - {"Off"})
                if (not held or t - q.end_ms > 150 or inside_line(t, lines) is None
                        or (sharp and abs(nearest(sharp, t) - t) <= 200)):
                    kept.append(p)
                    continue
                n += 1
                ok = [x for x in align_time(t, lines, beats, period)
                      if q.start_ms + HOLD_MS <= x <= p.end_ms - HOLD_MS]
                if ok:
                    p.start_ms = q.end_ms = frame_align(ok[0])
                    kept.append(p)
                else:
                    q.end_ms = p.end_ms
                    q.fade_out_ms = p.fade_out_ms
            out += kept
        all_placements[name] = out
    return n


def soften(all_placements: dict[str, list[EffectPlacement]], sharp: list[int], beats: list[int], skip) -> int:
    """Cross-fade neighboring held effects; ease lone ones in and out."""
    fade = max(400, min(FADE_MAX_MS, int(1.5 * beat_period(beats)))) if len(beats) > 3 else 700
    hard = lambda t: bool(sharp) and abs(nearest(sharp, t) - t) <= 200
    n = 0
    for name, ps in all_placements.items():
        if skip(name):
            continue
        rows: dict[tuple, list[EffectPlacement]] = {}
        for p in ps:
            rows.setdefault((p.submodel or "", p.layer), []).append(p)
        out: list[EffectPlacement] = []
        for (sub, layer), row in rows.items():
            row = sorted(row, key=lambda p: p.start_ms)
            if sub or not any(p.end_ms - p.start_ms >= HOLD_MS for p in row):
                for p in row:
                    p.layer = layer * 2
                out += row
                continue
            row = [replace(p, layer=layer * 2) for p in row]
            soft = [p.end_ms - p.start_ms >= HOLD_MS and p.effect_name not in _NO_FADE for p in row]
            span = [(p.start_ms, p.end_ms) for p in row]
            side = 0
            for i, p in enumerate(row):
                if i:
                    q, (qa, qb), (a, b) = row[i - 1], span[i - 1], span[i]
                    if soft[i] and soft[i - 1] and a - qb <= 150 and not hard(a):
                        ramp = p.effect_name == q.effect_name == "On" and p.color_palette == q.color_palette
                        if not ramp:
                            f = int(min(fade, 0.35 * (b - a), 0.35 * (qb - qa)))
                            side = 1 - side
                            q.end_ms, p.start_ms = frame_align(a + f // 2), frame_align(a - f // 2)
                            q.fade_out_ms, p.fade_in_ms = f, f
                            n += 1
                    elif soft[i] and not hard(a):
                        p.fade_in_ms = max(p.fade_in_ms, int(min(fade, 0.3 * (b - a))))
                    if soft[i - 1] and not q.fade_out_ms and not hard(qb) and (a - qb > 150 or not soft[i]):
                        q.fade_out_ms = int(min(fade, 0.3 * (qb - qa)))
                p.layer = layer * 2 + side
            for p, s, (a, b) in ((row[0], soft[0], span[0]), (row[-1], soft[-1], span[-1])):
                if s and p is row[0] and not hard(a) and not p.fade_in_ms:
                    p.fade_in_ms = int(min(fade, 0.3 * (b - a)))
                if s and p is row[-1] and not hard(b) and not p.fade_out_ms:
                    p.fade_out_ms = int(min(fade, 0.3 * (b - a)))
            for p in row:
                if hard(p.start_ms):
                    p.fade_in_ms = 0
                if hard(p.end_ms):
                    p.fade_out_ms = 0
            out += row
        all_placements[name] = out
    return n
