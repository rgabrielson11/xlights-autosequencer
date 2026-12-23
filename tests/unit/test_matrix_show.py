"""Tests for src/generator/matrix_show.py and hit colors."""
from types import SimpleNamespace as NS

from src.generator.lyric_hits import HitPlan, render_hits
from src.generator.matrix_show import matrix_hits, pick_mode, place_matrix

BEATS = list(range(0, 60_000, 500))
BARS = BEATS[::4]


def test_mode_defaults_to_effects():
    assert pick_mode(None) == "effects" and pick_mode("pictures") == "pictures"


def test_panel_uses_section_colors_and_no_pictures_or_overlaps():
    secs = [NS(start_ms=0, end_ms=20_000, energy_score=20, label="verse"),
            NS(start_ms=20_000, end_ms=60_000, energy_score=85, label="chorus")]
    ps = place_matrix("Matrix", secs, [["#0000FF", "#00FF00"], ["#FF0000", "#FFFF00"]], BARS, BEATS, [], 60_000)
    assert not {p.effect_name for p in ps} & {"Pictures", "Text", "Video"}
    for p in ps:
        assert set(p.color_palette) <= ({"#0000FF", "#00FF00"} if p.start_ms < 20_000 else {"#FF0000", "#FFFF00"})
    for layer in {p.layer for p in ps}:
        row = sorted((p for p in ps if p.layer == layer), key=lambda p: p.start_ms)
        assert all(a.end_ms <= b.start_ms for a, b in zip(row, row[1:]))
    base = sorted((p for p in ps if p.effect_name != "Shockwave"), key=lambda p: p.start_ms)
    assert base[0].start_ms == 0 and base[-1].end_ms == 60_000
    assert not [p for p in ps if p.effect_name == "Shockwave" and p.start_ms < 20_000]


def _hits(**kw):
    plan = HitPlan()
    plan.drives = [(0, 16_000)]
    return [p for p in render_hits(plan, BEATS, BEATS, "ALL", ["#FFFFFF", "#0050FF", "#FF00A0"], "heavy", **kw)[0]]


def test_beat_hits_wear_the_song_colors_or_white_on_request():
    got = _hits()
    assert {p.color_palette[0] for p in got} == {"#0050FF", "#FF00A0"}
    assert {p.color_palette[0] for p in _hits(white=True)} == {"#FFFFFF"}
    rings = matrix_hits("Matrix", got)
    assert [r.color_palette for r in rings] == [p.color_palette for p in got]
