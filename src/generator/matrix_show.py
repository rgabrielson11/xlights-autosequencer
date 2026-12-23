"""Matrix effects that go with the show (fork addition).

``matrix_mode`` chooses what the Matrix panel plays:

- ``effects``: full-panel motion in the section's own colors, picked by how
  loud the section is, with a ring on the downbeats of loud sections and on
  every whole-house hit. No pictures or GIFs.
- ``pictures``: the lyric-matched pictures (house style ``media_only``).

A video uploaded for the song still plays in either mode.
"""
from __future__ import annotations

from bisect import bisect_left
from typing import Optional

from src.generator.models import EffectPlacement, frame_align

MODES = ("effects", "pictures")
DEFAULT_MODE = "effects"
PHRASE_BARS = 8
FRONT, RING, BASE = 0, 1, 2            # lower layers render in front
# Patterns that fill the panel are turned down so it doesn't outshine the house.
_FILLS = {"Bars", "Plasma", "Butterfly"}
FILL_LEVEL, BUILD_FILL_LEVEL, BUILD_LEVEL = 45, 18, 45


def _butterfly(style, n):
    return "Butterfly", {"E_CHOICE_Butterfly_Colors": "Palette", "E_SLIDER_Butterfly_Style": str(style),
                         "E_SLIDER_Butterfly_Chunks": "1", "E_SLIDER_Butterfly_Skip": "2",
                         "E_SLIDER_Butterfly_Speed": "8"}


def _plasma(n):
    return "Plasma", {"E_CHOICE_Plasma_Color": "Normal", "E_SLIDER_Plasma_Style": "1",
                      "E_SLIDER_Plasma_Line_Density": "2", "E_SLIDER_Plasma_Speed": "8"}


def _wave(waves, thick, n):
    return "Wave", {"E_CHOICE_Wave_Type": "Sine", "E_CHOICE_Fill_Colors": "None", "E_CHECKBOX_Mirror_Wave": "1",
                    "E_SLIDER_Number_Waves": str(waves * 360), "E_SLIDER_Thickness_Percentage": str(thick),
                    "E_SLIDER_Wave_Height": "70", "E_TEXTCTRL_Wave_Speed": "12",
                    "E_CHOICE_Wave_Direction": "Right to Left"}


def _spirals(count, rot, n):
    return "Spirals", {"E_SLIDER_Spirals_Count": str(count), "E_SLIDER_Spirals_Rotation": str(rot),
                       "E_SLIDER_Spirals_Thickness": "50", "E_CHECKBOX_Spirals_Blend": "1",
                       "E_TEXTCTRL_Spirals_Movement": str(round(max(1, n / 8), 1))}


def _bars(direction, n):
    return "Bars", {"E_SLIDER_Bars_BarCount": "2", "E_CHOICE_Bars_Direction": direction,
                    "E_CHECKBOX_Bars_Gradient": "1", "E_TEXTCTRL_Bars_Cycles": str(round(max(1, n / 4), 1))}


def _pinwheel(arms, twist, speed, n):
    return "Pinwheel", {"E_SLIDER_Pinwheel_Arms": str(arms), "E_SLIDER_Pinwheel_ArmSize": "200",
                        "E_SLIDER_Pinwheel_Twist": str(twist), "E_SLIDER_Pinwheel_Speed": str(speed),
                        "E_SLIDER_Pinwheel_Thickness": "50", "E_CHOICE_Pinwheel_Style": "New Render Method",
                        "E_CHECKBOX_Pinwheel_Rotation": "1"}


def _ripple(shape, n):
    return "Ripple", {"E_CHOICE_Ripple_Object_To_Draw": shape, "E_CHOICE_Ripple_Movement": "Explode",
                      "E_SLIDER_Ripple_Thickness": "10", "E_TEXTCTRL_Ripple_Cycles": str(min(30.0, round(max(1, n / 4), 1)))}


# name -> (minimum, maximum section energy, builder taking the beats it lasts)
_LOOKS = [
    (0, 45, _plasma),
    (0, 45, lambda n: _wave(1, 12, n)),
    (0, 45, lambda n: _butterfly(2, n)),
    (0, 60, lambda n: _ripple("Circle", n)),
    (35, 75, lambda n: _spirals(2, 30, n)),
    (35, 75, lambda n: _wave(2, 20, n)),
    (35, 75, lambda n: _bars("Left", n)),
    (35, 80, lambda n: _butterfly(3, n)),
    (60, 101, lambda n: _pinwheel(6, 60, 12, n)),
    (60, 101, lambda n: _bars("H-expand", n)),
    (60, 101, lambda n: _spirals(4, 60, n)),
    (60, 101, lambda n: _ripple("Star", n)),
    (60, 101, lambda n: _pinwheel(10, -120, 16, n)),
]


def pick_mode(value: Optional[str]) -> str:
    return value if value in MODES else DEFAULT_MODE


def _ring(model, a, b, color, width=14) -> EffectPlacement:
    return EffectPlacement("Shockwave", "Shockwave", model, frame_align(a), frame_align(b), parameters={
        "E_SLIDER_Shockwave_CenterX": "50", "E_SLIDER_Shockwave_CenterY": "50",
        "E_SLIDER_Shockwave_Start_Radius": "1", "E_SLIDER_Shockwave_End_Radius": "120",
        "E_SLIDER_Shockwave_Start_Width": str(width), "E_SLIDER_Shockwave_End_Width": str(width * 2),
        "E_SLIDER_Shockwave_Accel": "3"}, color_palette=[color], buffer_style_override="Default")


def place_matrix(model: str, sections: list, colors: list[list[str]], bars: list[int], beats: list[int],
                 lines: list[tuple[int, int]], duration_ms: int, builds: list = (), seed: int = 0) -> list[EffectPlacement]:
    """Base looks per phrase plus downbeat rings. ``colors`` has one list per section."""
    from src.generator.phrasing import align_time, beat_period
    out: list[EffectPlacement] = []
    period = beat_period(beats)
    looks_of: dict[str, list[int]] = {}
    last = None
    count = 0
    quiet = [(int(a), int(b)) for a, b in builds]
    for sec, cs in zip(sections, colors):
        a, b = int(sec.start_ms), min(int(sec.end_ms), int(duration_ms))
        if b - a < 400:
            continue
        energy = int(sec.energy_score)
        label = f"{sec.label}|{energy // 34}"
        if label not in looks_of:                       # the same kind of section keeps the same looks
            fits = [i for i, (lo, hi, _) in enumerate(_LOOKS) if lo <= energy < hi]
            k = (seed + count) % len(fits)
            looks_of[label] = fits[k:] + fits[:k]
            count += 1
        inside = [x for x in bars if a + 2000 < x < b - 2000]
        cuts = [a]
        for x in inside[PHRASE_BARS - 1::PHRASE_BARS]:
            x = align_time(x, lines, beats, period)[0]
            if cuts[-1] + 4000 <= x <= b - 4000:
                cuts.append(x)
        for j, (s, e) in enumerate(zip(cuts, cuts[1:] + [b])):
            order = looks_of[label]
            i = order[j % len(order)]
            if i == last and len(order) > 1:
                i = order[(j + 1) % len(order)]
            last = i
            building = False
            for bs, be in quiet:                        # stay out of the first half of a build
                if bs <= s < be:
                    s = max(s, min((bs + be) // 2, e))
                    building = True
            if e - s < 400:
                continue
            name, params = _LOOKS[i][2]((e - s) / period)
            fill = name in _FILLS
            level = (BUILD_FILL_LEVEL if fill else BUILD_LEVEL) if building else FILL_LEVEL if fill else 100
            if level < 100:
                params["C_SLIDER_Brightness"] = str(level)
            pal = list(cs)
            if len(pal) == 1:
                pal = pal + ["#FFFFFF"]
            out.append(EffectPlacement(name, name, model, frame_align(s), frame_align(e), parameters=params,
                                       color_palette=pal, layer=BASE))
        if energy >= 60:
            for x, nx in zip(inside, inside[1:] + [b]):
                if any(bs <= x < be for bs, be in quiet):
                    continue
                r = _ring(model, x, min(x + int(1.5 * period), nx), cs[-1] if len(cs) > 1 else "#FFFFFF")
                r.layer = RING
                out.append(r)
    return out


def matrix_hits(model: str, hits: list[EffectPlacement]) -> list[EffectPlacement]:
    """A ring on the panel, in the hit's color, for each whole-house hit (a full lit panel is too much light)."""
    color = {h.start_ms: h.color_palette[0] for h in hits}
    starts = sorted(color)
    out = []
    for i, t in enumerate(starts):
        nxt = starts[i + 1] if i + 1 < len(starts) else t + 450
        e = min(t + 450, nxt)
        if e - t >= 75:
            p = _ring(model, t, e, color[t], 24)
            p.layer = FRONT
            out.append(p)
    return out
