"""Tests for src/generator/phrasing.py."""
from types import SimpleNamespace as NS

from src.generator.models import EffectPlacement
from src.generator.phrasing import align_sections, sharp_points, soften, sung_lines

BEATS = list(range(0, 60_000, 500))


def _words(*spec):
    return [{"label": w, "start_ms": t, "end_ms": t + 200} for w, t in spec]


LYRICS = [{"t_ms": 9200, "text": "one two three"}, {"t_ms": 13_100, "text": "four five"}]
WORDS = _words(("ONE", 10_050), ("TWO", 11_000), ("THREE", 12_600), ("FOUR", 14_020), ("FIVE", 15_500))


def _secs(*cuts, energy=(50, 50, 50)):
    return [NS(start_ms=a, end_ms=b, energy_score=e) for a, b, e in zip(cuts, cuts[1:], energy)]


def test_lines_use_the_real_word_times():
    assert sung_lines(LYRICS, WORDS) == [(10_050, 12_600), (14_020, 15_500)]


def test_boundary_mid_line_moves_to_a_line_start_on_the_beat():
    s = _secs(0, 12_400, 40_000)
    align_sections(s, sung_lines(LYRICS, WORDS), BEATS)
    assert s[0].end_ms == s[1].start_ms == 14_000


def test_boundary_in_an_instrumental_only_snaps_to_the_beat():
    s = _secs(0, 30_140, 50_000)
    align_sections(s, sung_lines(LYRICS, WORDS), BEATS)
    assert s[1].start_ms == 30_000


def _held(cut):
    return {"G": [EffectPlacement("Wave", "Wave", "G", 0, cut, color_palette=["#FF0000"]),
                  EffectPlacement("Marquee", "Marquee", "G", cut, 20_000, color_palette=["#0000FF"])]}


def test_ordinary_change_cross_fades_on_two_layers():
    ps = _held(10_000)
    assert soften(ps, [], BEATS, lambda n: False) == 1
    a, b = sorted(ps["G"], key=lambda p: p.start_ms)
    assert b.start_ms < 10_000 < a.end_ms and a.layer != b.layer
    assert a.fade_out_ms == b.fade_in_ms >= 400


def test_big_moment_stays_sharp():
    ps = _held(10_000)
    assert soften(ps, [10_000], BEATS, lambda n: False) == 0
    a, b = sorted(ps["G"], key=lambda p: p.start_ms)
    assert a.end_ms == b.start_ms == 10_000 and not a.fade_out_ms and not b.fade_in_ms


def test_beat_effects_are_left_crisp():
    ps = {"G": [EffectPlacement("On", "On", "G", t, t + 250) for t in range(0, 5000, 500)]}
    soften(ps, [], BEATS, lambda n: False)
    assert all(not p.fade_in_ms and not p.fade_out_ms for p in ps["G"])


def test_sharp_points_need_a_real_jump():
    s = _secs(0, 10_000, 20_000, 30_000, energy=(40, 50, 95))
    assert sharp_points(s, [], []) == [20_000]


def test_settle_moves_mid_line_handover_to_a_line_start_or_holds():
    from src.generator.models import EffectPlacement
    from src.generator.phrasing import settle
    beats = list(range(0, 20001, 500))
    lines = [(4000, 7000), (8000, 11000)]
    mk = lambda *cuts: {"Arch": [EffectPlacement("On", "On", "Arch", a, b, color_palette=["#FF0000"]) for a, b in zip(cuts, cuts[1:])]}
    ps = mk(0, 5000, 12000)
    assert settle(ps, lines, beats, [], lambda n: False) == 1
    assert [(p.start_ms, p.end_ms) for p in ps["Arch"]] == [(0, 4000), (4000, 12000)]
    ps = mk(4000, 5500, 7000, 12000)            # no room for a change inside the line
    settle(ps, lines, beats, [], lambda n: False)
    assert all(p.start_ms not in (5500,) for p in ps["Arch"])
    ps = mk(0, 5000, 12000)
    assert settle(ps, lines, beats, [5000], lambda n: False) == 0      # big moments stay put


def test_unpunctuated_words_still_split_into_phrases():
    from src.generator.phrasing import sung_lines
    ws = [{"label": w, "start_ms": i * 300, "end_ms": i * 300 + 280} for i, w in enumerate(
        "I GOT A FEELING THAT TONIGHT'S GONNA BE A GOOD NIGHT, THAT TONIGHT'S GONNA BE A GOOD NIGHT,".split())]
    assert len(sung_lines(None, ws)) == 2
