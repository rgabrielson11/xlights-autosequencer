"""Emphasis accents at musical changes (fork addition).

The song story already detects "moments" (silence gaps, vocal entries,
energy surges) but the generator never used them. This pass picks a few
musically meaningful ones and adds a short whole-house accent:

* break hit -- a gap followed within BREAK_WINDOW_MS by a strong hit
  (stop-time passages such as the "whistle" stops in Two Front Teeth). The
  house dims during the gap ("stop-time"), then the hit fires a white flash
  or a color pop, alternating.
* peak hit -- one of the song's top-ranked surges/entries that is not at a
  section start (the impact accent already covers those). Alternates white
  flash and color pop.

So all three treatments rotate: stop-time where the music leaves a gap,
flash and color pop everywhere. Accents stay rare (spacing + caps), and any
moment dismissed in the review UI is skipped. Placed on 01_BASE_All_FADES,
the same top-of-display group the end-of-song fade and crash accents use.

Toggle: GenerationConfig.emphasis_accents.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Optional

from src.generator.models import EffectPlacement, frame_align

EMPHASIS_GROUP = "01_BASE_All_FADES"

BREAK_WINDOW_MS = 1500     # hit must follow the gap within this
MIN_GAP_MS = 150           # shorter gaps are not a real stop
MAX_DIM_MS = 1500          # never dim longer than this
BREAK_SPACING_MS = 600     # stop-time hits can come in quick runs
PEAK_SPACING_MS = 2000     # peaks stay well apart from any other accent
SECTION_START_GUARD_MS = 1500
EDGE_GUARD_MS = 2000
AVOID_MARGIN_MS = 1500     # around crash accents
MAX_BREAKS = 10
SECONDS_PER_PEAK = 15      # peak cap: one per this many seconds (min 3)
FLASH_MS = 350
POP_MS = 600
DIM_LEVEL = "15"           # % brightness while dimmed


@dataclass
class EmphasisPoint:
    time_ms: int
    kind: str                       # "break" or "peak"
    gap_start_ms: Optional[int] = None
    rank: int = 999


def _t_ms(m: dict) -> int:
    return int(round(float(m.get("time", 0.0)) * 1000))


def _is_hit(m: dict) -> bool:
    t = m.get("type")
    i = float(m.get("intensity") or 0.0)
    return (t == "vocal_entry" and i >= 2.0) or (t == "energy_surge" and i >= 0.5)


def detect_emphasis_points(
    moments: Iterable[dict],
    section_starts_ms: Iterable[int],
    duration_ms: int,
    *,
    audible_start_ms: int = 0,
    end_exclusion_ms: Optional[int] = None,
    avoid_ms: Iterable[int] = (),
) -> list[EmphasisPoint]:
    ms = sorted((m for m in moments if not m.get("dismissed")), key=_t_ms)
    starts = list(section_starts_ms)
    avoid = list(avoid_ms)
    lo = audible_start_ms + EDGE_GUARD_MS
    hi = duration_ms - EDGE_GUARD_MS
    if end_exclusion_ms is not None:
        hi = min(hi, end_exclusion_ms - 500)

    def clear(t: int) -> bool:
        return lo <= t <= hi and all(abs(t - a) >= AVOID_MARGIN_MS for a in avoid)

    # Break hits.
    breaks: list[EmphasisPoint] = []
    for s in (m for m in ms if m.get("type") == "silence"):
        s_ms = _t_ms(s)
        hits = [m for m in ms if _is_hit(m) and s_ms < _t_ms(m) <= s_ms + BREAK_WINDOW_MS]
        if not hits:
            continue
        h = hits[0]
        h_ms = _t_ms(h)
        if h_ms - s_ms < MIN_GAP_MS:
            continue
        gap_start = max(s_ms, h_ms - MAX_DIM_MS)
        if not (clear(h_ms) and clear(gap_start)):
            continue
        breaks.append(EmphasisPoint(h_ms, "break", gap_start, int(h.get("rank") or 999)))
    chosen: list[EmphasisPoint] = []
    for p in sorted(breaks, key=lambda p: p.rank):
        if len(chosen) >= MAX_BREAKS:
            break
        if any(abs(p.time_ms - c.time_ms) < BREAK_SPACING_MS for c in chosen):
            continue
        chosen.append(p)

    # Peak hits.
    rank_cut = max(8, int(len(ms) * 0.12))
    peak_cap = max(3, duration_ms // (SECONDS_PER_PEAK * 1000))
    peaks = [
        EmphasisPoint(_t_ms(m), "peak", None, int(m.get("rank") or 999))
        for m in ms
        if _is_hit(m) and int(m.get("rank") or 999) <= rank_cut
    ]
    n_peaks = 0
    for p in sorted(peaks, key=lambda p: p.rank):
        if n_peaks >= peak_cap:
            break
        if not clear(p.time_ms):
            continue
        if any(abs(p.time_ms - s) < SECTION_START_GUARD_MS for s in starts):
            continue
        if any(abs(p.time_ms - c.time_ms) < PEAK_SPACING_MS
               or (c.gap_start_ms is not None and abs(p.time_ms - c.gap_start_ms) < PEAK_SPACING_MS)
               for c in chosen):
            continue
        chosen.append(p)
        n_peaks += 1

    return sorted(chosen, key=lambda p: p.time_ms)


def place_emphasis(
    points: list[EmphasisPoint],
    accent_palette: Optional[list[str]],
    shockwave_params: Optional[dict] = None,
    on_xlights_id: str = "On",
) -> list[EffectPlacement]:
    """Turn emphasis points into non-overlapping placements on EMPHASIS_GROUP."""
    pop_colors = [c for c in (accent_palette or []) if c and c.upper() != "#FFFFFF"][:2] or ["#FFD700"]
    out: list[EffectPlacement] = []
    hit_idx = 0
    for i, p in enumerate(points):
        next_start = None
        if i + 1 < len(points):
            nxt = points[i + 1]
            next_start = nxt.gap_start_ms if nxt.gap_start_ms is not None else nxt.time_ms
        prev_end = out[-1].end_ms if out else 0

        if p.kind == "break" and p.gap_start_ms is not None:
            d0 = frame_align(max(p.gap_start_ms, prev_end))
            d1 = frame_align(p.time_ms)
            if d1 - d0 >= MIN_GAP_MS // 2:
                out.append(EffectPlacement(
                    effect_name="On", xlights_id=on_xlights_id, model_or_group=EMPHASIS_GROUP,
                    start_ms=d0, end_ms=d1,
                    parameters={
                        "E_TEXTCTRL_Eff_On_Start": DIM_LEVEL,
                        "E_TEXTCTRL_Eff_On_End": DIM_LEVEL,
                        "T_CHOICE_LayerMethod": "Min",
                        "T_SLIDER_EffectLayerMix": "0",
                    },
                    color_palette=["#FFFFFF"],
                ))
                prev_end = d1

        use_pop = hit_idx % 2 == 1
        hit_idx += 1
        length = POP_MS if use_pop else FLASH_MS
        h0 = frame_align(max(p.time_ms, prev_end))
        h1 = p.time_ms + length
        if next_start is not None:
            h1 = min(h1, next_start)
        h1 = frame_align(h1)
        if h1 - h0 < 100:
            continue
        if use_pop:
            params = dict(shockwave_params or {})
            params["T_CHOICE_LayerMethod"] = "Max"
            out.append(EffectPlacement(
                effect_name="Shockwave", xlights_id="Shockwave", model_or_group=EMPHASIS_GROUP,
                start_ms=h0, end_ms=h1, parameters=params, color_palette=list(pop_colors),
            ))
        else:
            out.append(EffectPlacement(
                effect_name="On", xlights_id=on_xlights_id, model_or_group=EMPHASIS_GROUP,
                start_ms=h0, end_ms=h1,
                parameters={
                    "E_TEXTCTRL_Eff_On_Start": "100",
                    "E_TEXTCTRL_Eff_On_End": "0",
                    "T_CHOICE_LayerMethod": "Max",
                    "T_SLIDER_EffectLayerMix": "0",
                },
                color_palette=["#FFFFFF"],
            ))
    return out
