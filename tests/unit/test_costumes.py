"""Fork: singing-prop costumes (subModel On effects) and section-split Faces."""
from types import SimpleNamespace as NS
from src.generator.house_style import HouseStyle, place_costumes, split_faces_at_sections
from src.generator.models import EffectPlacement
from src.generator.xsq_writer import _remove_overlaps_per_layer

STYLE = HouseStyle.from_dict({"costumes": {"GBM": {
    "parts": {"Body": "#804000", "Hat": "#FF0000", "Missing": "#000000"},
    "steady": ["Body"], "looks": ["steady", "sparkle", "shimmer"]}}})
PROP = NS(name="GBM", sub_models=[NS(name="Body"), NS(name="Hat")])
SECS = [NS(start_ms=1000, end_ms=5000), NS(start_ms=5000, end_ms=9000), NS(start_ms=9500, end_ms=12000)]


def test_costume_covers_song_per_section_and_rotates_looks():
    out = place_costumes([PROP], SECS, 13000, STYLE)["GBM"]
    hats = sorted((p for p in out if p.submodel == "Hat"), key=lambda p: p.start_ms)
    assert [(p.start_ms, p.end_ms) for p in hats] == [(0, 5000), (5000, 9500), (9500, 13000)]
    assert [p.music_sparkles for p in hats] == [0, 40, 0]
    assert hats[2].parameters.get("E_CHECKBOX_On_Shimmer") == "1"
    body = [p for p in out if p.submodel == "Body"]
    assert all(p.music_sparkles == 0 and not p.parameters for p in body)
    assert not any(p.submodel == "Missing" for p in out)
    assert {p.color_palette[0] for p in body} == {"#804000"}


def test_faces_split_at_word_gap_near_boundary():
    f = EffectPlacement(effect_name="Faces", xlights_id="Faces", model_or_group="GBM", start_ms=0, end_ms=20000)
    words = [{"start_ms": 1000, "end_ms": 9800}, {"start_ms": 10400, "end_ms": 19000}]
    parts = split_faces_at_sections([f], [10000], words)
    assert [(p.start_ms, p.end_ms) for p in parts] == [(0, 10100), (10100, 20000)]


def test_submodel_layers_do_not_trim_model_layer():
    face = EffectPlacement(effect_name="Faces", xlights_id="Faces", model_or_group="GBM", start_ms=0, end_ms=10000)
    hat = EffectPlacement(effect_name="On", xlights_id="On", model_or_group="GBM", start_ms=0, end_ms=10000, submodel="Hat")
    out = _remove_overlaps_per_layer([face, hat])
    assert {(p.effect_name, p.end_ms) for p in out} == {("Faces", 10000), ("On", 10000)}


def test_whole_song_costume_is_one_steady_span():
    st = HouseStyle.from_dict({"costumes": {"GBM": {"parts": {"Hat": "#FF0000"}, "whole_song": True,
                                                    "looks": ["steady", "sparkle"]}}})
    out = place_costumes([PROP], SECS, 13000, st)["GBM"]
    assert [(p.start_ms, p.end_ms, p.music_sparkles) for p in out] == [(0, 13000, 0)]


def test_break_long_holds_splits_and_varies():
    from src.generator.house_style import break_long_holds
    cuts = [8000, 16000, 24000]
    wash = EffectPlacement(effect_name="Color Wash", xlights_id="Color Wash", model_or_group="08_HERO_FYTree",
                           start_ms=0, end_ms=32000, color_palette=["#FF0000", "#00FF00"], fade_in_ms=500, fade_out_ms=700)
    stack = EffectPlacement(effect_name="Pinwheel", xlights_id="Pinwheel", model_or_group="01_BASE_All",
                            start_ms=0, end_ms=32000, color_palette=["#FFFFFF"], layer=1)
    face = EffectPlacement(effect_name="Faces", xlights_id="Faces", model_or_group="GBM", start_ms=0, end_ms=32000)
    short = EffectPlacement(effect_name="On", xlights_id="On", model_or_group="X", start_ms=7000, end_ms=9000)
    ge = {"08_HERO_FYTree": [wash], "01_BASE_All": [stack], "GBM": [face], "X": [short]}
    assert break_long_holds(ge, cuts) == 2
    w = ge["08_HERO_FYTree"]
    assert [(p.start_ms, p.end_ms) for p in w] == [(0, 8000), (8000, 16000), (16000, 24000), (24000, 32000)]
    assert [p.color_palette[0] for p in w] == ["#FF0000", "#00FF00", "#FF0000", "#00FF00"]
    assert (w[0].fade_in_ms, w[0].fade_out_ms, w[-1].fade_out_ms, w[1].fade_in_ms) == (500, 0, 700, 0)
    assert [(p.start_ms, p.end_ms) for p in ge["01_BASE_All"]] == [(8000, 16000), (24000, 32000)]
    assert ge["GBM"] == [face] and ge["X"] == [short]


def test_cut_points_follow_lyric_lines_with_bar_fallback():
    from src.generator.house_style import hold_cut_points
    beats = list(range(0, 60001, 500)); bars = list(range(0, 60001, 2000))
    lines = [{"t_ms": 4100, "text": "one"}, {"t_ms": 10950, "text": "two"}, {"t_ms": 11300, "text": "three"}]
    words = [{"start_ms": 4100, "end_ms": 9000}, {"start_ms": 11000, "end_ms": 20000}]
    pts = hold_cut_points(lines, words, beats, bars, 60000, 4)
    assert pts[:3] == [4000, 11000, 20000]        # line starts snapped; 11300 merged; vocals stop at 20000
    assert pts[3:] == [28000, 36000, 44000, 52000]  # instrumental: every 4 bars after the vocals stop
