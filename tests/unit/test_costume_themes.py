"""Tests for src/generator/costume_themes.py."""
from types import SimpleNamespace as NS

from src.generator.costume_themes import apply_costume_themes, pick_theme
from src.generator.models import EffectPlacement

SPEC = {"theme": "auto", "auto_themes": {"christmas": "christmas", "general": "show_colors"}}
PARTS = ["Body Outline", "Hat", "Hat Fur", "Scarf", "Cuffs"]


def test_pick_theme():
    assert pick_theme(SPEC, "christmas") == "christmas"
    assert pick_theme(SPEC, "general") == "show_colors"
    assert pick_theme(SPEC, "general", {"costume": "christmas"}) == "christmas"
    assert pick_theme({}, "general") == "christmas"


def _run(occasion):
    man = [EffectPlacement("Faces", "Faces", "Man", 0, 20000, color_palette=["#FFFFFF"])] + [
        EffectPlacement("On", "On", "Man", 0, 20000, color_palette=["#804000"], submodel=p) for p in PARTS]
    house = [EffectPlacement("On", "On", "Arch", 0, 10000, color_palette=["#0000FF"]),
             EffectPlacement("On", "On", "Arch", 10000, 20000, color_palette=["#FF0000"])]
    allp = {"Man": man, "Arch": house}
    style = NS(costumes={"Man": SPEC}, always_lit={}, matches=lambda n, pats: n in pats)
    secs = [NS(start_ms=0, end_ms=10000), NS(start_ms=10000, end_ms=20000)]
    apply_costume_themes(allp, style, ["#FFFFFF", "#0000FF", "#FF0000"], occasion, None, secs, 20000, [])
    return allp["Man"]


def test_follows_show_colors_without_going_dark_and_keeps_face():
    out = _run("general")
    assert [p.color_palette for p in out if p.effect_name == "Faces"] == [["#FFFFFF"]]
    for part in PARTS:
        row = sorted((p for p in out if p.submodel == part), key=lambda p: p.start_ms)
        assert [p.color_palette for p in row] == [["#0000FF"], ["#0000FF", "#FF0000"], ["#FF0000"]]
        assert row[0].start_ms == 0 and row[-1].end_ms == 20000
        assert all(a.end_ms == b.start_ms for a, b in zip(row, row[1:]))


def test_christmas_untouched():
    assert {tuple(p.color_palette) for p in _run("christmas") if p.submodel} == {("#804000",)}
