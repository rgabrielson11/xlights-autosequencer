"""Tests for role-based effect timing (src/generator/rhythm_roles.py)."""
from types import SimpleNamespace as NS

import pytest

from src.generator import rhythm_roles as rr

BEAT = 500  # 120 BPM


def _mark(t, label=""):
    return NS(time_ms=t, label=label)


def _hier(n_beats=64, kicks=None, snares=None, source_hash="h1"):
    beats = [_mark(i * BEAT, str(i % 4 + 1)) for i in range(n_beats)]
    bars = [_mark(i * BEAT) for i in range(0, n_beats, 4)]
    return NS(
        beats=NS(marks=beats), bars=NS(marks=bars), estimated_bpm=120.0,
        duration_ms=n_beats * BEAT, source_hash=source_hash,
        kick_hits=[_mark(t) for t in (kicks or [])],
        snare_hits=[_mark(t) for t in (snares or [])],
    )


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    rr._STYLE_CACHE.clear()
    rr._SECTION_SHIFT.clear()
    monkeypatch.delenv("XLIGHT_RHYTHM_STYLE", raising=False)
    monkeypatch.delenv("XLIGHT_RHYTHM_ROLES", raising=False)


def test_roles():
    assert rr.role_for("Shockwave") == "punch"
    assert rr.role_for("Morph") == "backbeat"
    assert rr.role_for("Single Strand") == "chase"
    assert rr.role_for("Spirals") == "texture"
    assert rr.role_for("On") is None


def test_enabled_env(monkeypatch):
    assert rr.enabled()
    monkeypatch.setenv("XLIGHT_RHYTHM_ROLES", "off")
    assert not rr.enabled()


def test_style_auto_and_override(monkeypatch):
    busy = _hier(kicks=[i * BEAT for i in range(64)], snares=[i * BEAT for i in range(1, 64, 2)])
    busy.estimated_bpm = 128.0
    assert rr.song_style(busy) == "busy"
    sparse = _hier(source_hash="h2")
    sparse.estimated_bpm = 70.0
    assert rr.song_style(sparse) == "minimal"
    monkeypatch.setenv("XLIGHT_RHYTHM_STYLE", "texture")
    assert rr.song_style(busy) == "texture"


def test_punch_follows_kicks(monkeypatch):
    monkeypatch.setenv("XLIGHT_RHYTHM_STYLE", "instrument")
    kicks = [0, 1000, 1250, 3000, 5000]
    h = _hier(kicks=kicks)
    spans = rr.plan_spans("punch", h, 0, 8000, 50)
    starts = [a for a, _ in spans]
    assert starts == [0, 1000, 3000, 5000]          # 1250 thinned (< 1 beat after 1000)
    assert all(b - a <= BEAT for a, b in spans)       # ~1 beat long


def test_punch_without_kicks_uses_half_bar_beats(monkeypatch):
    monkeypatch.setenv("XLIGHT_RHYTHM_STYLE", "busy")
    spans = rr.plan_spans("punch", _hier(), 0, 4000, 50)
    assert [a for a, _ in spans] == [0, 1000, 2000, 3000]   # beats 1 and 3


def test_texture_bar_blocks_cover_section(monkeypatch):
    monkeypatch.setenv("XLIGHT_RHYTHM_STYLE", "texture")   # 2-bar textures
    spans = rr.plan_spans("texture", _hier(), 0, 16000, 50)
    assert spans[0][0] == 0 and spans[-1][1] == 16000
    assert all(b == c for (_, b), (c, _) in zip(spans, spans[1:]))   # back to back
    assert all(abs((b - a) - 4000) < 1 for a, b in spans)             # 2 bars each


def test_section_shift_is_relative(monkeypatch):
    monkeypatch.setenv("XLIGHT_RHYTHM_STYLE", "instrument")
    h = _hier()
    secs = [NS(start_ms=0, energy_score=100), NS(start_ms=8000, energy_score=100),
            NS(start_ms=16000, energy_score=76), NS(start_ms=24000, energy_score=10)]
    shifts = rr.set_section_shifts(h, secs)
    assert shifts == {0: 0, 8000: 0, 16000: -1, 24000: -2}
    assert rr.section_profile(h, 100, 0).name == "instrument"
    assert rr.section_profile(h, 76, 16000).name == "texture"
    assert rr.section_profile(h, 10, 24000).name == "minimal"


def _pl(name, a, b, layer=0):
    return NS(effect_name=name, start_ms=a, end_ms=b, layer=layer, parameters={}, fade_in_ms=0, fade_out_ms=0)


def test_reshape_merges_texture_run_and_keeps_isolated_accents(monkeypatch):
    monkeypatch.setenv("XLIGHT_RHYTHM_STYLE", "busy")       # 1-bar textures
    h = _hier()
    run = [_pl("Spirals", i * BEAT, (i + 1) * BEAT) for i in range(8)]   # 8 x 1-beat
    lone = _pl("Shockwave", 9000, 9500)
    ge = {"G": run + [lone]}
    n = rr.reshape_group_effects(ge, h, NS(start_ms=0, energy_score=50))
    assert n == 1
    spirals = [p for p in ge["G"] if p.effect_name == "Spirals"]
    assert [(p.start_ms, p.end_ms) for p in spirals] == [(0, 2000), (2000, 4000)]
    assert any(p is lone for p in ge["G"])


def test_profiles_get_sparser_step_by_step():
    ps = [rr.PROFILES[n] for n in rr.STYLES]          # sparse -> dense
    assert all(a.punch_min_gap_beats >= b.punch_min_gap_beats for a, b in zip(ps, ps[1:]))
    assert all(a.chase_step_beats >= b.chase_step_beats for a, b in zip(ps, ps[1:]))
    assert all(a.texture_bars >= b.texture_bars for a, b in zip(ps, ps[1:]))
