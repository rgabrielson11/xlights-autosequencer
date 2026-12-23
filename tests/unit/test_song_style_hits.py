"""Tests for the fork's song_style.py and lyric_hits.py."""
import json
from types import SimpleNamespace as NS

from src.generator import lyric_hits as L
from src.generator import song_style as S
from src.generator.models import EffectPlacement

BEATS = list(range(0, 120_000, 500))


def _w(label, t):
    return {"label": label, "start_ms": t, "end_ms": t + 300}


def _sec(a, b, e, label="verse"):
    return NS(label=label, start_ms=a, end_ms=b, energy_score=e)


def test_title_stem_and_phrase_hooks():
    assert L.find_hooks([_w("THUNDER", 10_000), _w("AH", 12_000), _w("THUNDERSTRUCK", 20_000), _w("X", 60_000)],
                        "Thunderstruck") == [10_000, 20_000]
    words = [_w("SHUT", 1000), _w("UP", 1200), _w("AND", 1400), _w("DANCE", 1600), _w("DANCE", 30_000)]
    assert L.find_hooks(words, "Shut Up and Dance") == [1600]


def test_requested_words_never_crowd_title_hits():
    words = [_w("FIREWORK", 10_000), _w("IGNITE", 11_000), _w("IGNITE", 30_000), _w("X", 60_000)]
    assert L.find_hooks(words, "Firework", ["ignite"]) == [10_000, 30_000]


def _plan(level, words=()):
    drums = [b for b in BEATS if 40_000 <= b < 100_000]
    return L.build_hit_plan(list(words), "Boomtown", [_sec(0, 40_000, 20), _sec(40_000, 70_000, 95, "chorus")],
                            BEATS, drums, [], [], 120_000, {"hits": level}), drums


def test_drop_shout_and_hook_split():
    p, _ = _plan("full", [_w("BOOM", 20_000), _w("BOOM", 50_000)])
    assert p.shouts == [20_000] and p.hooks == [50_000]
    assert len(p.drops) == 1 and abs(p.drops[0] - 40_000) <= 500


def test_light_level_has_no_blackouts_or_drives():
    p, drums = _plan("light", [_w("BOOM", 20_000)])
    out, dark = L.render_hits(p, BEATS, drums, "ALL", ["#FFFFFF"], "light")
    assert out and not dark and not p.drives and not p.drops


def test_flash_rate_and_overlap():
    p, drums = _plan("heavy", [_w("BOOM", t) for t in (50_000, 51_600, 53_300)])
    out, _ = L.render_hits(p, BEATS, drums, "ALL", ["#FFFFFF", "#0000FF"], "heavy")
    ons = [x.start_ms for x in out if x.effect_name == "On"]
    assert max(sum(1 for y in ons if s <= y < s + 1000) for s in ons) <= L.MAX_FLASHES_PER_SEC
    assert all(a.end_ms <= b.start_ms for a, b in zip(out, out[1:]))


def test_black_out_cuts_and_keeps():
    ps = {"Tree": [EffectPlacement("On", "On", "Tree", 0, 10_000)], "Sign": [EffectPlacement("On", "On", "Sign", 0, 10_000)]}
    L.black_out(ps, [(4000, 5000)], lambda n: n == "Sign")
    assert [(p.start_ms, p.end_ms) for p in ps["Tree"]] == [(0, 4000), (5000, 10_000)]
    assert len(ps["Sign"]) == 1


def test_style_saved_reused_and_editable(tmp_path, monkeypatch):
    monkeypatch.delenv("XLIGHT_OLLAMA_URL", raising=False)
    a = tmp_path / "Thunderstruck.mp3"
    s = S.get_song_style(a, "Thunderstruck", "AC/DC", "thunder thunder")
    assert s["palette"] == "storm"
    f = S.style_path(a)
    f.write_text(json.dumps({"palette": "steel", "hits": "light"}))
    assert S.get_song_style(a, "Thunderstruck", "AC/DC")["palette"] == "steel"


def test_storm_ranks_pink_themes_out():
    pink, blue, cyan = (NS(name=n, palette=p) for n, p in
                        (("pink", ["#FF00FF", "#B000B0"]), ("blue", ["#0040FF"]), ("cyan", ["#4488FF"])))
    assert pink not in S.rank_themes([pink, blue, cyan], {"palette": "storm"})
