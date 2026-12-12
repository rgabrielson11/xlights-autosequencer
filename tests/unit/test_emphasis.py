"""Tests for src/generator/emphasis.py and house-style always_lit."""
from types import SimpleNamespace

from src.generator.emphasis import detect_emphasis_points, place_emphasis
from src.generator.house_style import HouseStyle, place_always_lit


def _m(t, typ, intensity=1.0, rank=50, dismissed=False):
    return {"time": t, "type": typ, "intensity": intensity, "rank": rank, "dismissed": dismissed}


def test_break_hit_detected_with_dim_window():
    moments = [_m(30.0, "silence"), _m(30.4, "vocal_entry", 3.0, rank=12)]
    pts = detect_emphasis_points(moments, [0], 120_000)
    assert len(pts) == 1 and pts[0].kind == "break"
    assert pts[0].gap_start_ms == 30_000 and pts[0].time_ms == 30_400


def test_peak_skips_section_start_and_dismissed():
    moments = [
        _m(20.0, "energy_surge", 1.0, rank=1),          # at a section start
        _m(50.0, "energy_surge", 1.0, rank=2, dismissed=True),
        _m(70.0, "energy_surge", 1.0, rank=3),
    ]
    pts = detect_emphasis_points(moments, [0, 20_000], 120_000)
    assert [p.time_ms for p in pts] == [70_000]


def test_edges_and_crash_avoided():
    moments = [_m(1.0, "energy_surge", 1.0, rank=1), _m(60.0, "energy_surge", 1.0, rank=2),
               _m(119.0, "energy_surge", 1.0, rank=3)]
    assert detect_emphasis_points(moments, [0], 120_000, avoid_ms=[60_500]) == []


def test_placements_rotate_and_never_overlap():
    moments = [_m(30.0, "silence"), _m(30.4, "vocal_entry", 3.0, rank=12),
               _m(31.0, "silence"), _m(31.3, "vocal_entry", 3.0, rank=13),
               _m(60.0, "energy_surge", 1.0, rank=1), _m(80.0, "energy_surge", 1.0, rank=2)]
    pts = detect_emphasis_points(moments, [0], 120_000)
    out = place_emphasis(pts, ["#FF0000"], {})
    kinds = [(p.effect_name, p.parameters.get("T_CHOICE_LayerMethod")) for p in out]
    assert ("On", "Min") in kinds and ("On", "Max") in kinds and ("Shockwave", "Max") in kinds
    for a, b in zip(out, out[1:]):
        assert a.end_ms <= b.start_ms
    assert all(p.model_or_group == "01_BASE_All_FADES" for p in out)


def test_always_lit_places_whole_song_on():
    style = HouseStyle.from_dict({"always_lit": {"props": ["TuneTo*"], "color": "red", "level": 80},
                                  "colors": {"set": {"red": "#FF0000"}}})
    props = [SimpleNamespace(name="TuneTo_F_13Node"), SimpleNamespace(name="Megatree")]
    out = place_always_lit(props, 90_000, style)
    assert list(out) == ["TuneTo_F_13Node"]
    p = out["TuneTo_F_13Node"][0]
    assert (p.start_ms, p.end_ms, p.color_palette) == (0, 90_000, ["#FF0000"])
    assert p.parameters["E_TEXTCTRL_Eff_On_Start"] == "80"


def test_always_lit_off_when_unset():
    assert place_always_lit([SimpleNamespace(name="TuneTo_F")], 1000, HouseStyle()) == {}
