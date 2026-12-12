"""Tests for src/analyzer/lyric_retime.py."""
from src.analyzer.lyric_retime import retime_lines


def _heard(text, start_ms, step=300):
    return [{"label": w, "start_ms": start_ms + i * step} for i, w in enumerate(text.split())]


LINES = [(10_000, "all i want for christmas"), (20_000, "is my two front teeth"),
         (30_000, "a line nobody sings here"), (40_000, "gee if i could only whistle")]


def test_lines_move_to_where_they_are_sung():
    heard = (_heard("all i want for christmas", 7_000) + _heard("is my two front teeth", 15_000)
             + _heard("gee if i could only whistle", 29_000))
    out, rep = retime_lines(LINES, heard, 60_000)
    assert rep["applied"]
    assert [t for t, _ in out][:2] == [7_000, 15_000]
    assert out[3][0] == 29_000
    assert 15_000 < out[2][0] < 29_000          # unmatched line squeezed between neighbors
    assert [txt for _, txt in out] == [txt for _, txt in LINES]


def test_weak_match_keeps_original():
    out, rep = retime_lines(LINES, _heard("completely different words entirely here now ok", 0), 60_000)
    assert out == LINES and not rep["applied"]


def test_order_preserved_and_within_song():
    heard = _heard("gee if i could only whistle all i want for christmas is my two front teeth", 1_000)
    out, _ = retime_lines(LINES, heard, 12_000)
    ts = [t for t, _ in out]
    assert ts == sorted(ts) and ts[-1] <= 12_000
