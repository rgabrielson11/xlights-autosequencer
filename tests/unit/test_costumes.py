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


def test_motifs_highlights_pulse_and_wave():
    from src.generator.house_style import apply_motifs
    st = HouseStyle.from_dict({
        "highlights": {"props": ["Fence"], "effects": {"On": 1, "Wave": 1}},
        "motifs": {"beat_pulse": {"group": "08_HERO_Megatree"},
                   "wave": {"props": ["Arch*"], "group": "06_PROP_Arch", "tail_steps": 2}}})
    props = [NS(name="Fence", norm_x=0.5), NS(name="Arch2", norm_x=0.9), NS(name="Arch1", norm_x=0.1)]
    theme = NS(palette=["#FF0000", "#FFFFFF"])
    quiet = NS(section=NS(start_ms=0, end_ms=4000, energy_score=20), theme=theme,
               group_effects={"06_PROP_Arch": ["old"], "08_HERO_Megatree": ["keep"]})
    loud = NS(section=NS(start_ms=4000, end_ms=8000, energy_score=80), theme=theme,
              group_effects={"08_HERO_Megatree": ["old"], "06_PROP_Arch": ["keep"]})
    beats = list(range(0, 8001, 500)); bars = list(range(0, 8001, 2000))
    c = apply_motifs([quiet, loud], props, beats, bars, [2000, 6000], st)
    assert c["highlight"] == 4 and c["beat_pulse"] == 8 and c["wave"] == 4
    assert quiet.group_effects["06_PROP_Arch"] == [] and quiet.group_effects["08_HERO_Megatree"] == ["keep"]
    assert loud.group_effects["06_PROP_Arch"] == ["keep"]
    pulses = loud.group_effects["08_HERO_Megatree"]
    assert pulses[0].parameters["E_TEXTCTRL_Eff_On_Start"] == "100" and pulses[1].parameters["E_TEXTCTRL_Eff_On_Start"] == "70"
    first_bar = sorted((p.start_ms, p.model_or_group) for k in ("Arch1", "Arch2") for p in quiet.group_effects[k] if p.start_ms < 2000)
    assert [n for _, n in first_bar] == ["Arch1", "Arch2"]   # left to right on bar 1
    fence = quiet.group_effects["Fence"]
    assert [(p.start_ms, p.end_ms) for p in fence] == [(0, 2000), (2000, 4000)] and fence[0].effect_name != fence[1].effect_name


def test_highlights_and_washes_keep_out_of_groups():
    from src.generator.house_style import apply_to_groups
    from src.grouper.grouper import PowerGroup
    st = HouseStyle.from_dict({"highlights": {"props": ["Fence"]}, "keep_out_of_house_washes": ["Megatree"]})
    groups = [PowerGroup(name="01_BASE_All", tier=1, members=["Fence", "Megatree", "Wreath"]),
              PowerGroup(name="08_HERO_Megatree", tier=8, members=["Megatree"]),
              PowerGroup(name="06_PROP_Line", tier=6, members=["Fence"])]
    out = {g.name: g.members for g in apply_to_groups(groups, [NS(name=n) for n in ("Fence", "Megatree", "Wreath")], st)}
    assert out == {"01_BASE_All": ["Wreath"], "08_HERO_Megatree": ["Megatree"]}


def test_house_colors_snap_by_hue_keep_brightness_and_skip_costume():
    from src.generator.house_style import apply_house_colors, snap_color
    cs = {"red": "#FF0000", "green": "#00C000", "white": "#FFFFFF", "warm_white": "#FFE2B0", "gold": "#FFB000"}
    assert snap_color("#FFFF00", cs, "warm_white") == "#FFB000"
    assert snap_color("#CC00CC", cs, "warm_white") == "#CC0000"       # magenta -> red, same brightness
    assert snap_color("#FFF3E8", cs, "warm_white") == "#FFE2B0"       # pale warm -> warm white
    assert snap_color("#000000", cs, "warm_white") == "#000000"
    st = HouseStyle.from_dict({"colors": {"set": cs, "warm_white": "warm_white"}})
    a = EffectPlacement(effect_name="On", xlights_id="On", model_or_group="X", start_ms=0, end_ms=1, color_palette=["#FFFF00"])
    hat = EffectPlacement(effect_name="On", xlights_id="On", model_or_group="GBM", start_ms=0, end_ms=1,
                          color_palette=["#804000"], submodel="Body")
    assert apply_house_colors({"X": [a], "GBM": [hat]}, st) == 1
    assert a.color_palette == ["#FFB000"] and hat.color_palette == ["#804000"]


def test_whole_song_face_replaces_regions():
    from src.generator.house_style import whole_song_faces
    st = HouseStyle.from_dict({"costumes": {"GBM": {"parts": {}, "face": {"whole_song": True, "fade_ms": 1500}}}})
    f1 = EffectPlacement(effect_name="Faces", xlights_id="Faces", model_or_group="GBM", start_ms=5000, end_ms=9000,
                         parameters={"E_CHOICE_Faces_FaceDefinition": "Singing Face"})
    f2 = EffectPlacement(effect_name="Faces", xlights_id="Faces", model_or_group="GBM", start_ms=12000, end_ms=20000)
    hat = EffectPlacement(effect_name="On", xlights_id="On", model_or_group="GBM", start_ms=0, end_ms=30000, submodel="Hat")
    ve = {"GBM": [f1, f2, hat]}
    assert whole_song_faces(ve, st, 30000) == 1
    faces = [p for p in ve["GBM"] if p.effect_name == "Faces"]
    assert len(faces) == 1 and (faces[0].start_ms, faces[0].end_ms) == (0, 30000)
    assert faces[0].parameters["E_CHECKBOX_Faces_SuppressWhenNotSinging"] == "0"
    assert faces[0].parameters["E_CHOICE_Faces_FaceDefinition"] == "Singing Face"
    assert (faces[0].fade_in_ms, faces[0].fade_out_ms) == (1500, 1500) and hat in ve["GBM"]


def test_limit_pictures_to_panel():
    from src.generator.house_style import limit_pictures
    from src.grouper.grouper import PowerGroup
    st = HouseStyle.from_dict({"pictures_on": ["Matrix"]})
    groups = [PowerGroup(name="08_HERO_Matrix", tier=8, members=["Matrix"]),
              PowerGroup(name="08_HERO_Megatree", tier=8, members=["Megatree"])]
    out = limit_pictures({"08_HERO_Matrix": [1], "08_HERO_Megatree": [2]}, groups, st)
    assert out == {"08_HERO_Matrix": [1]}
    assert limit_pictures({"a": [1]}, groups, None) == {"a": [1]}


def test_strip_media_only_keeps_lyrics_and_pictures():
    from src.generator.house_style import strip_media_only
    from src.grouper.grouper import PowerGroup
    st = HouseStyle.from_dict({"media_only": {"props": ["Matrix"]}})
    mk = lambda n, g: EffectPlacement(effect_name=n, xlights_id=n, model_or_group=g, start_ms=0, end_ms=1)
    ap = {"08_HERO_Matrix": [mk("Spirals", "08_HERO_Matrix"), mk("Pictures", "08_HERO_Matrix")],
          "Matrix": [mk("Text", "Matrix"), mk("On", "Matrix")],
          "01_BASE_All": [mk("Spirals", "01_BASE_All")]}
    groups = [PowerGroup(name="08_HERO_Matrix", tier=8, members=["Matrix"]),
              PowerGroup(name="01_BASE_All", tier=1, members=["Matrix", "Wreath"])]
    assert strip_media_only(ap, groups, st) == 2
    assert [p.effect_name for p in ap["08_HERO_Matrix"]] == ["Pictures"]
    assert [p.effect_name for p in ap["Matrix"]] == ["Text"]
    assert len(ap["01_BASE_All"]) == 1
