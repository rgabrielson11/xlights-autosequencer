"""Tests for the fork's house style profile (src/generator/house_style.py)."""
from __future__ import annotations

import json
from dataclasses import dataclass, field

import pytest

from src.generator.house_style import HouseStyle, apply_to_groups, load_house_style
from src.grouper.grouper import PowerGroup


@dataclass
class _V:
    name: str
    base_effect: str


@dataclass
class _Prop:
    name: str
    display_as: str = "Custom"
    pixel_count: int = 100
    aspect_ratio: float = 1.0
    sub_models: list = field(default_factory=list)


STYLE = HouseStyle.from_dict({
    "roles": {"featured": ["Megatree", "Star"], "ensemble": ["Arch[0-9]*"]},
    "prop_shapes": {"Snow*": "radial"},
    "extra_groups": [{"name": "06_PROP_Spin", "tier": 6, "members": ["Spin*"]}],
    "effects_by_shape": {"radial": {"Shockwave": 3, "Ripple": 1.5}},
    "prop_effects": {"Megatree": {"Spirals": 2}},
})


def test_score_uses_shape_override_and_prop_table():
    snow = PowerGroup("06_PROP_Snow", 6, ["Snow L", "Snow R"], prop_type="outline")
    assert STYLE.score("Shockwave", snow) == 1.0
    assert STYLE.score("Ripple", snow) == 0.5
    assert STYLE.score("Bars", snow) == STYLE.unlisted_score
    mega = PowerGroup("08_HERO_Megatree", 8, ["Megatree"], prop_type="tree")
    assert STYLE.score("Spirals", mega) == 1.0
    assert STYLE.score("Bars", PowerGroup("x", 6, ["Fence"], prop_type="outline")) is None


def test_blend_reorders_toward_house_effects():
    snow = PowerGroup("06_PROP_Snow", 6, ["Snow L", "Snow R"], prop_type="outline")
    results = [(_V("bars", "Bars"), 0.8, {}), (_V("shock", "Shockwave"), 0.7, {})]
    blended = STYLE.blend(results, snow)
    assert blended[0][0].name == "shock"
    assert "house_style" in blended[0][2]


def test_blend_noop_without_table():
    g = PowerGroup("x", 6, ["Fence"], prop_type="outline")
    results = [(_V("a", "Bars"), 0.8, {})]
    assert STYLE.blend(results, g) is results


def test_pick_is_seeded_and_varies_with_seed():
    results = [(_V(f"v{i}", "On"), 0.80 - i * 0.01, {}) for i in range(5)]
    assert STYLE.pick(results, "0:1:g") is STYLE.pick(results, "0:1:g")
    picks = {STYLE.pick(results, f"{seed}:1:g")[0].name for seed in range(40)}
    assert len(picks) > 1


def test_pick_never_leaves_window():
    results = [(_V("top", "On"), 0.9, {}), (_V("far", "On"), 0.5, {})]
    assert all(STYLE.pick(results, str(s))[0].name == "top" for s in range(30))


def test_apply_to_groups_roles():
    props = [_Prop("Megatree", "Tree"), _Prop("Star", "Star"), _Prop("Arch1", "Arches"),
             _Prop("Spin L"), _Prop("Spin R"), _Prop("Snow L"), _Prop("Snow R")]
    groups = [
        PowerGroup("08_HERO_Megatree", 8, ["Megatree"], prop_type="tree"),
        PowerGroup("08_HERO_Arch1", 8, ["Arch1"], prop_type="arch"),
        PowerGroup("06_PROP_Snow", 6, ["Snow L", "Snow R"], prop_type="outline"),
    ]
    out = {g.name: g for g in apply_to_groups(groups, props, STYLE)}
    assert "08_HERO_Arch1" not in out                     # ensemble never hero
    assert out["08_HERO_Star"].members == ["Star"]        # featured -> hero
    assert list(out).count("08_HERO_Megatree") == 1       # no duplicate hero
    assert out["06_PROP_Spin"].members == ["Spin L", "Spin R"]
    assert out["06_PROP_Snow"].prop_type == "radial"


def test_load_switches(tmp_path, monkeypatch):
    f = tmp_path / "house_style.json"
    f.write_text(json.dumps({"roles": {"featured": ["X"]}}))
    monkeypatch.setenv("XLIGHT_HOUSE_STYLE", "")
    monkeypatch.setenv("XLIGHT_LAYOUT_DIR", str(tmp_path))
    assert load_house_style().featured == ["X"]
    monkeypatch.setenv("XLIGHT_HOUSE_STYLE", "off")
    assert load_house_style() is None
    monkeypatch.setenv("XLIGHT_HOUSE_STYLE", str(tmp_path / "missing.json"))
    assert load_house_style() is None
    bad = tmp_path / "bad.json"; bad.write_text("{nope")
    monkeypatch.setenv("XLIGHT_HOUSE_STYLE", str(bad))
    assert load_house_style() is None


def test_shape_override_skips_canvas_tiers():
    props = [_Prop("Snow L"), _Prop("Snow R")]
    groups = [PowerGroup("01_BASE_All", 1, ["Snow L", "Snow R"], prop_type="outline"),
              PowerGroup("06_PROP_Snow", 6, ["Snow L", "Snow R"], prop_type="outline")]
    out = {g.name: g for g in apply_to_groups(groups, props, STYLE)}
    assert out["01_BASE_All"].prop_type == "outline"
    assert out["06_PROP_Snow"].prop_type == "radial"


def test_exclude_from_groups_removes_prop_everywhere():
    from types import SimpleNamespace as NS
    from src.generator.house_style import HouseStyle, apply_to_groups
    from src.grouper.grouper import PowerGroup
    props = [NS(name=n) for n in ("Megatree", "Arch1", "Gingerbread Man")]
    groups = [
        PowerGroup(name="01_BASE_All", tier=1, members=["Megatree", "Arch1", "Gingerbread Man"], prop_type="tree"),
        PowerGroup(name="04_BEAT_1", tier=4, members=["Gingerbread Man"], prop_type="custom"),
    ]
    style = HouseStyle.from_dict({"exclude_from_groups": ["Gingerbread*"], "roles": {"featured": ["Gingerbread*"]}})
    out = apply_to_groups(groups, props, style)
    assert all("Gingerbread Man" not in g.members for g in out)
    assert [g.name for g in out] == ["01_BASE_All"]
