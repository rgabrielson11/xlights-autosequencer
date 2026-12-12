"""Tests for src/story/lyric_structure.py (lyric-driven verse/chorus split)."""
from src.story.lyric_structure import (
    find_chorus_lines,
    refine_roles_from_lyrics,
)

CHORUS = ["All I want is my two front teeth", "My two front teeth", "See my two front teeth"]
VERSE_A = ["It seems so long since I could say", "Sister Susie sitting on a thistle"]
VERSE_B = ["Gosh oh gee how happy I would be", "If I could only whistle"]


def _lines(texts, start_ms=10_000, step_ms=4_000):
    return [{"t_ms": start_ms + i * step_ms, "duration_ms": step_ms, "text": t}
            for i, t in enumerate(texts)]


def _sec(sid, role, start, end):
    return {"id": sid, "role": role, "role_confidence": 0.9, "start": start, "end": end,
            "duration": end - start, "boundary_refinements": []}


def test_chorus_lines_found_from_repetition():
    texts = CHORUS + VERSE_A + CHORUS + VERSE_B + CHORUS
    assert find_chorus_lines(texts) == {0, 1, 2, 5, 6, 7, 10, 11, 12}


def test_no_repetition_no_chorus():
    assert find_chorus_lines(["one", "two", "three", "four", "five"]) == set()


def test_long_chorus_sections_split_into_chorus_and_verse():
    texts = CHORUS + VERSE_A + CHORUS + VERSE_A + CHORUS
    lines = _lines(texts)  # 10s .. 62s, lines every 4s
    sections = [
        _sec("s01", "pre_chorus", 0.0, 9.0),
        _sec("s02", "chorus", 9.0, 30.0),
        _sec("s03", "chorus", 30.0, 51.0),
        _sec("s04", "chorus", 51.0, 70.0),
    ]
    out, notes = refine_roles_from_lyrics(sections, lines)
    roles = [s["role"] for s in out]
    assert roles[0] == "intro"
    assert "verse" in roles
    assert roles.count("chorus") >= 3
    assert [s["id"] for s in out] == [f"s{i:02d}" for i in range(1, len(out) + 1)]
    for a, b in zip(out, out[1:]):
        assert a["end"] == b["start"]
    assert notes


def test_existing_non_chorus_labels_kept():
    texts = CHORUS + VERSE_A + CHORUS
    lines = _lines(texts)
    sections = [
        _sec("s01", "verse", 0.0, 9.5),
        _sec("s02", "chorus", 9.5, 21.75),
        _sec("s03", "bridge", 21.75, 29.75),
        _sec("s04", "chorus", 29.75, 45.0),
    ]
    out, _ = refine_roles_from_lyrics(sections, lines)
    assert [s["role"] for s in out] == ["intro", "chorus", "bridge", "chorus"]


def test_no_lyrics_is_noop():
    sections = [_sec("s01", "chorus", 0.0, 30.0)]
    out, notes = refine_roles_from_lyrics(sections, [])
    assert out is sections and notes == []


def test_disabled_by_env(monkeypatch):
    from src.story import lyric_structure
    monkeypatch.setenv("XLIGHT_LYRIC_STRUCTURE", "0")
    assert not lyric_structure.enabled()
