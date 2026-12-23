"""Tests for src/generator/intro_build.py (staged intros)."""
from types import SimpleNamespace as NS

from src.generator.intro_build import beat_grid, detect_build, place_build

FPS = 40
BEATS = list(range(30_000, 120_000, 500))
CFG = {"lanes": [{"props": ["Star"], "as": "glow"}, {"props": ["Arch[0-9]*"], "as": "sweep"},
                 {"props": ["Eaves", "Fence"], "as": "chase"}, {"props": ["Megatree"], "as": "spiral"}]}
NAMES = ["Megatree", "Star", "Arch10", "Arch2", "Eaves", "Fence", "Matrix"]


def _curve(*parts):
    return NS(fps=FPS, values=[v for level, sec in parts for v in [level] * int(sec * FPS)])


def _climb():
    mix = NS(fps=FPS, values=[int(8 + 42 * min(1, i / (20 * FPS))) for i in range(120 * FPS)])
    return mix, _curve((0, 30), (20, 90))


def test_climb_lands_on_the_drums():
    mix, drums = _climb()
    start, land = detect_build(mix, drums, BEATS, [30_000, 30_500])
    assert start < 500 and land == 30_000


def test_sudden_jump_is_the_landing():
    start, land = detect_build(_curve((5, 9), (45, 100)), _curve((0, 109)), list(range(0, 100_000, 500)), [])
    assert abs(land - 9000) <= 500


def test_loud_or_short_openings_are_left_alone():
    assert detect_build(_curve((45, 100)), None, BEATS, []) is None
    assert detect_build(_curve((5, 3), (45, 100)), None, BEATS, []) is None


def test_grid_reaches_back_before_the_drums():
    g = beat_grid(BEATS, 30_000)
    assert g[0] < 500 and {b - a for a, b in zip(g, g[1:])} == {500}


def test_build_enters_in_order_brightens_and_goes_dark_before_landing():
    mix, _ = _climb()
    out = place_build((0, 30_000), CFG, NAMES, mix, BEATS, ["#FFFFFF", "#0040FF"])
    first = {k: min(p.start_ms for p in v) for k, v in out.items()}
    assert first["Star"] == 0 and first["Star"] < first["Arch2"] < first["Eaves"] < first["Megatree"]
    assert "Matrix" not in out
    assert max(p.end_ms for v in out.values() for p in v) <= 29_525
    for v in out.values():
        assert all(a.end_ms <= b.start_ms for a, b in zip(v, v[1:]))
    star = [int(p.parameters["E_TEXTCTRL_Eff_On_End"]) for p in out["Star"]]
    assert max(star[:3]) < 35 < max(star[-3:])


def test_breakdown_rebuilds_to_the_drop_on_a_bar():
    from src.generator.intro_build import detect_rebuilds
    bars = list(range(0, 120_000, 2000))
    mix = _curve((60, 40), (20, 16), (60, 60))
    drums = bass = _curve((30, 40), (0, 16), (30, 60))
    assert detect_rebuilds(mix, drums, bass, bars) == [(40_000, 56_000)]
    sung = [{"start_ms": t} for t in range(41_000, 55_000, 500)]
    short = [b for b in range(0, 120_000, 1000)]
    assert detect_rebuilds(mix, drums, bass, short, sung) == [(48_000, 56_000)]
