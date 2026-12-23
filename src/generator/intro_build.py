"""Intro builds: start with almost nothing and add props until the band lands (fork addition).

Songs such as The Final Countdown open quietly and climb for a while before the
drums (or full mix) arrive. For those, everything before the landing point is
replaced by a staged build: one group of props at a time, each entering dim and
brightening with the music, the hero prop last, then a beat of black and a hit
on the landing.

A song qualifies when its first seconds are well below its usual loudness and
the climb lasts at least MIN_BUILD_MS. Songs that start loud are untouched.

Breakdowns get the same treatment (detect_rebuilds): where drums and bass drop
out and later slam back in, the lights fall away and climb again. If someone is
singing through it, only the last eight bars build.

The order comes from house_style.json:
  "intro_build": {"lanes": [{"props": ["Star"], "as": "glow"}, ...]}
"as" is one of glow, sweep, twinkle, chase, pulse, spiral. No lanes = off.
Per song, <stem>_style.json can say "build": [start_ms, end_ms], or false.
"""
from __future__ import annotations

import logging
import re
from bisect import bisect_left
from fnmatch import fnmatchcase
from typing import Optional

from src.generator.models import EffectPlacement

logger = logging.getLogger(__name__)

QUIET_START = 0.64      # opening level relative to the song's loud level
ARRIVED = 0.85          # "full" level, relative to loud
MIN_BUILD_MS = 7500
MAX_BUILD_MS = 90_000
LOOK_MS = 90_000          # "usual loudness" is judged on this opening stretch
JUMP = 0.42              # a rise this big (of loud) within about a second is the landing
DRUMS_AFTER_MS = 30_000   # drums this soon after the mix is full are the real landing
REBUILD_MAX_MS = 64_000
FLOOR = 0.18            # brightness of the first prop


def _smooth(v: list[int], n: int) -> list[float]:
    out, run = [], 0.0
    for i, x in enumerate(v):
        run += x - (v[i - n] if i >= n else 0)
        out.append(run / min(i + 1, n))
    return out[n // 2:] + out[-1:] * (n // 2) if len(out) > n else out


def _pct(v: list[float], p: float) -> float:
    s = sorted(v)
    return s[min(len(s) - 1, int(len(s) * p))] if s else 0.0


def _first_sustained(v: list[float], level: float, hold: int) -> Optional[int]:
    run = 0
    for i, x in enumerate(v):
        run = run + 1 if x >= level else 0
        if run >= hold:
            return i - hold + 1
    return None


def beat_grid(beats: list[int], until_ms: int) -> list[int]:
    """Beats from 0 on: detectors often start only when the drums do."""
    if len(beats) < 9:
        return list(range(0, until_ms + 4000, 500))
    b = sorted(beats)
    gaps = sorted(y - x for x, y in zip(b[:33], b[1:33]))
    period = max(250, gaps[len(gaps) // 2])
    head, t = [], b[0] - period
    while t >= 0:
        head.append(int(t))
        t -= period
    return head[::-1] + b


def detect_build(mix, drums, beats: list[int], hits: list[int]) -> Optional[tuple[int, int]]:
    """(start_ms, landing_ms) of an intro build, or None. mix/drums are ValueCurves."""
    if mix is None or not mix.values or mix.fps <= 0:
        return None
    fps = mix.fps
    sm = _smooth(mix.values, 2 * fps)
    look = LOOK_MS * fps // 1000
    loud = _pct(sm[:look], 0.7)
    lead = next((i for i, x in enumerate(mix.values) if x > 1), 0)
    opening = mix.values[lead:lead + 4 * fps]
    if loud <= 0 or not opening or sum(opening) / len(opening) > QUIET_START * loud:
        return None
    full = _first_sustained(sm, ARRIVED * loud, 3 * fps)
    if full is None:
        return None
    land, curve = full, mix.values
    jump = None
    for i in range(lead + MIN_BUILD_MS * fps // 1000 - fps, full):
        after = mix.values[i + fps // 2:i + 4 * fps]
        prior = mix.values[max(lead, i - 3 * fps):i]
        if after and prior and sum(after) / len(after) - sum(prior) / len(prior) >= JUMP * loud:
            jump = i
            break
    if jump is not None:
        land = jump
    elif drums is not None and drums.values and drums.fps == fps:
        ds = _smooth(drums.values, 2 * fps)
        want = 0.6 * _pct(ds[:look], 0.7)
        entry = _first_sustained(ds, want, 3 * fps)
        thin = sum(ds[full:full + 2 * fps]) / (2 * fps) < 0.5 * want      # no drums yet when the mix is full
        if entry is not None and thin and full < entry <= full + DRUMS_AFTER_MS * fps // 1000:
            land, curve = entry, drums.values
    # Exact landing: the sharpest rise nearby, on the beat (or on a drum hit).
    h = max(1, fps // 2)
    lo, hi = max(h, land - 2 * fps), min(len(curve) - h, land + 2 * fps)
    if hi <= lo:
        return None
    best = max(range(lo, hi), key=lambda i: sum(curve[i:i + h]) - sum(curve[i - h:i]))
    t = int(best * 1000 / fps)
    for marks, r in ((sorted(hits), 350), (sorted(beats), 300)):
        near = [m for m in marks if abs(m - t) <= r]
        if near:
            t = min(near, key=lambda m: abs(m - t))
            break
    start = int(lead * 1000 / fps)
    if not MIN_BUILD_MS <= t - start <= MAX_BUILD_MS:
        return None
    return start, t


def detect_rebuilds(mix, drums, bass, bars: list[int], words: Optional[list[dict]] = None,
                    after_ms: int = 0) -> list[tuple[int, int]]:
    """Breakdown spans (start_ms, landing_ms) after after_ms, on bar lines."""
    if any(c is None or not c.values or c.fps <= 0 for c in (mix, drums, bass)) or len(bars) < 8:
        return []
    fps = mix.fps
    if drums.fps != fps or bass.fps != fps:
        return []
    n = min(len(mix.values), len(drums.values), len(bass.values))
    power = _smooth([drums.values[i] + bass.values[i] for i in range(n)], 2 * fps)
    sm = _smooth(mix.values[:n], 2 * fps)
    loud, loud_mix = _pct(power, 0.75), _pct(sm, 0.75)
    if loud <= 5:
        return []
    ms = lambda i: int(i * 1000 / fps)
    snap = lambda t: min(bars, key=lambda b: abs(b - t))
    bar = sorted(b - a for a, b in zip(bars, bars[1:]))[len(bars) // 2 - 1]
    out: list[tuple[int, int]] = []
    i, begin = max(1, after_ms * fps // 1000), None
    while i < n:
        if begin is None:
            if power[i] < 0.5 * loud:
                begin = i
        elif power[i] >= 0.75 * loud and sm[i] >= 0.78 * loud_mix:
            hold = power[i:i + 4 * fps]
            if sum(hold) / len(hold) >= 0.75 * loud and i < n - 6 * fps:
                h = fps // 2
                lo, hi = max(h, i - 2 * fps), min(n - h, i + 2 * fps)
                raw = [drums.values[k] + bass.values[k] + mix.values[k] for k in range(n)]
                at = max(range(lo, hi), key=lambda k: sum(raw[k:k + h]) - sum(raw[k - h:k]))
                a, z = snap(ms(begin)), snap(ms(at))
                sung = sum(1 for w in words or [] if a <= w["start_ms"] < z)
                if sung > 8:
                    a = max(a, snap(z - 8 * bar))
                a = max(a, snap(z - REBUILD_MAX_MS))
                valley = min(power[begin:i])
                if z - a >= 4 * bar - 50 and valley < 0.35 * loud:
                    out.append((a, z))
                begin = None
        i += 1
    return out


def _natural(s: str) -> list:
    return [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", s)]


def _lanes(cfg: dict, names: list[str]) -> list[tuple[list[str], str]]:
    out, used = [], set()
    for lane in cfg.get("lanes") or []:
        props = []
        for pat in lane.get("props") or []:
            props += [n for n in sorted(names, key=_natural) if n not in used and n not in props and fnmatchcase(n, pat)]
        if props:
            used.update(props)
            out.append((props, lane.get("as", "glow")))
    return out


def _dim(c: str, k: float) -> str:
    c = c.lstrip("#")
    return "#" + "".join(f"{max(0, min(255, round(int(c[i:i + 2], 16) * k))):02X}" for i in (0, 2, 4))


def place_build(span: tuple[int, int], cfg: dict, names: list[str], mix, beats: list[int],
                colors: list[str], blackout: bool = True, opening: int = 1,
                ) -> dict[str, list[EffectPlacement]]:
    """``opening``: how many lanes are on from the first moment."""
    start, land = span
    lanes = _lanes(cfg, names)
    if not lanes:
        return {}
    grid = [b for b in beat_grid(beats, land) if start <= b < land - 120]
    if not grid or grid[0] > start + 60:
        grid = [start] + grid
    period = (grid[-1] - grid[0]) / max(1, len(grid) - 1) if len(grid) > 1 else 500
    end = int(land - (period if blackout else 0))
    fps = mix.fps
    sm = _smooth(mix.values, 2 * fps)
    base = _pct(sm[int(start * fps / 1000):int(start * fps / 1000) + 3 * fps], 0.2)
    first = int(start * fps / 1000)
    top = max(max(sm[first: max(first + 1, int(land * fps / 1000))]), base + 1)
    peak, climb = 0.0, [0.0] * first
    for x in sm[first: int(land * fps / 1000) + 1]:
        peak = max(peak, (x - base) / (top - base))
        climb.append(max(0.0, min(1.0, peak)))

    def energy(t: float) -> float:
        return climb[min(len(climb) - 1, max(0, int(t * fps / 1000)))] if climb else 1.0

    def level(t: float) -> float:
        k = 0.5 * energy(t) + 0.5 * (t - start) / max(1, land - start)
        return FLOOR + (1 - FLOOR) * max(0.0, min(1.0, k)) ** 1.3

    # Entrances: halfway between "evenly spaced" and "when the music gets there".
    n = len(lanes)
    opening = max(1, min(opening, n - 1))
    enter = [start] * opening
    m = n - opening + 1
    for i in range(1, m):
        even = start + (end - start) * i / m
        want = next((j * 1000 / fps for j, c in enumerate(climb) if j >= first and c >= i / m), even)
        t = max((even + min(max(want, start), end)) / 2, enter[-1] + (end - start) / m * 0.45)
        enter.append(min(grid, key=lambda b: abs(b - t)))
    chroma = [c for c in colors if len(set(re.findall("..", c.lstrip("#").upper()))) > 1] or ["#FFFFFF"]

    out: dict[str, list[EffectPlacement]] = {}

    def put(prop, name, a, b, pal, fade=0, **params):
        a, b = max(a, start), min(b, end)
        if b - a >= 75:
            out.setdefault(prop, []).append(EffectPlacement(name, name, prop, int(a), int(b), parameters=params, color_palette=pal, fade_in_ms=fade))

    def on(prop, a, b, c, u, v):
        put(prop, "On", a, b, [c], E_TEXTCTRL_Eff_On_Start=str(round(u * 100)), E_TEXTCTRL_Eff_On_End=str(round(v * 100)))

    bars = grid[::4] + [end]
    hero_in = enter[-1]
    for li, ((props, how), t0) in enumerate(zip(lanes, enter)):
        col = chroma[li % len(chroma)]
        cuts = [t0] + [b for b in bars if t0 + 200 < b < end] + [end]
        for bi, (a, b) in enumerate(zip(cuts, cuts[1:])):
            la, lb = level(a), level(b)
            fast = a >= hero_in and li != n - 1
            alt = chroma[(li + bi) % len(chroma)] if fast else col
            if how == "glow":
                for p in props:
                    u, v = (la * 0.35, lb) if bi % 2 == 0 else (la, lb * 0.35)
                    on(p, a, b, "#FFFFFF", 0 if bi == 0 else u, v)
            elif how == "sweep":
                order = props if bi % 2 == 0 else props[::-1]
                reps = 2 if fast else 1
                for r in range(reps):
                    s = a + (b - a) * r / reps
                    step = (b - a) / reps / len(order)
                    for i, p in enumerate(order):
                        x = s + i * step
                        on(p, x, min(x + step * 4, s + (b - a) / reps), alt, la, 0)
            elif how == "twinkle":
                for p in props:
                    put(p, "Twinkle", a, b, [_dim(alt, (la + lb) / 2), _dim("#FFFFFF", (la + lb) / 2)],
                        E_CHECKBOX_Twinkle_ReRandom="1", E_CHECKBOX_Twinkle_Strobe="0",
                        E_CHOICE_Twinkle_Style="New Render Method", E_SLIDER_Twinkle_Steps="30",
                        E_SLIDER_Twinkle_Count=str(3 + round(9 * la)), fade=1000 if bi == 0 else 0)
            elif how == "chase":
                for i, p in enumerate(props):
                    if bi >= i:      # one outline per bar
                        put(p, "Single Strand", a, b, [_dim(alt, (la + lb) / 2)],
                            E_NOTEBOOK_SSEFFECT_TYPE="Chase", E_CHECKBOX_Chase_Group_All="0",
                            E_CHOICE_SingleStrand_Colors="Palette", E_CHOICE_Fade_Type="From Head",
                            E_CHOICE_Chase_Type1="Left-Right" if bi % 2 == 0 else "Right-Left",
                            E_SLIDER_Color_Mix1=str(25 + round(35 * la)), E_SLIDER_Number_Chases="2" if fast else "1",
                            E_TEXTCTRL_Chase_Offset="0.0", E_TEXTCTRL_Chase_Rotations="2.0" if fast else "1.0")
            elif how == "pulse":
                bb = [x for x in grid if a <= x < b] or [a]
                for i, x in enumerate(bb):
                    y = bb[i + 1] if i + 1 < len(bb) else b
                    for j, p in enumerate(props):
                        if (i + j) % 2 == 0:
                            on(p, x, y, alt, level(x), level(x) * 0.15)
            elif how == "spiral":
                for p in props:
                    if b >= end - 10 and bi > 0:
                        on(p, a, b, "#FFFFFF", 0.1, 1.0)         # last bar: swell to white
                        continue
                    put(p, "Spirals", a, b, [_dim(chroma[bi % len(chroma)], la), _dim("#FFFFFF", la)],
                        E_CHECKBOX_Spirals_3D="1", E_CHECKBOX_Spirals_Blend="1", E_SLIDER_Spirals_Count=str(2 + round(2 * la)),
                        E_SLIDER_Spirals_Rotation="20", E_SLIDER_Spirals_Thickness=str(25 + round(35 * la)),
                        E_TEXTCTRL_Spirals_Movement=str(round((2 + 5 * la) * (1 if bi % 2 == 0 else -1), 1)),
                        fade=750 if bi == 0 else 0)
    logger.info("intro build %d-%d ms, entrances %s", start, land, enter)
    return out
