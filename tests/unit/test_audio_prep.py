"""Tests for the fork's import audio prep (src/review/audio_prep.py)."""
import shutil
import subprocess
from pathlib import Path

import pytest

from src.review import audio_prep as ap


@pytest.mark.parametrize("stem,expected", [
    ("Ariana Grande - Santa Tell Me (Lyrics)", ("Ariana Grande", "Santa Tell Me")),
    ("The Ronettes - Sleigh Ride (Official Music Video)", ("The Ronettes", "Sleigh Ride")),
    ("Jingle Bell Rock", (None, "Jingle Bell Rock")),
    ("09 Let It Snow", (None, "Let It Snow")),
])
def test_clean_name(stem, expected):
    assert ap.clean_name(stem) == expected


def test_looks_junky():
    assert ap.looks_junky("Ariana Grande - Santa Tell Me (Lyrics)", "Rap Samurai")
    assert ap.looks_junky("Sleigh Ride (Official Music Video)", "The Ronettes")
    assert ap.looks_junky("Song", None)
    assert not ap.looks_junky("Blue Christmas", "Elvis Presley")


def _make_mp3(path: Path, title=None, artist=None):
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg not available")
    cmd = ["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
           "-c:a", "libmp3lame", "-b:a", "128k"]
    if title:
        cmd += ["-metadata", f"title={title}"]
    if artist:
        cmd += ["-metadata", f"artist={artist}"]
    subprocess.run(cmd + [str(path)], check=True)


def _tags(path):
    import mutagen
    f = mutagen.File(str(path), easy=True)
    return (f.get("title") or [None])[0], (f.get("artist") or [None])[0]


def test_fix_tags_keeps_good_tags_and_fixes_junk(tmp_path, monkeypatch):
    calls = []

    def fake_lookup(title, artist):
        calls.append((title, artist))
        if (title, artist) == ("Santa Tell Me", "Ariana Grande"):
            return {"title": "Santa Tell Me", "artist": "Ariana Grande", "album": "Comp", "date": "2014",
                    "musicbrainz_trackid": "id-1"}
        if (title, artist) == ("Blue Christmas", "Elvis Presley"):
            return {"title": "Blue Christmas", "artist": "Elvis Presley", "album": "Comp", "date": "1957",
                    "musicbrainz_trackid": "id-2"}
        return None

    monkeypatch.setattr(ap, "lookup", fake_lookup)
    junk = tmp_path / "junk.mp3"
    _make_mp3(junk, "Ariana Grande - Santa Tell Me (Lyrics)", "Rap Samurai")
    r = ap.fix_tags(junk, "Ariana Grande - Santa Tell Me (Lyrics).mp3")
    assert r["source"] == "filename" and _tags(junk) == ("Santa Tell Me", "Ariana Grande")
    assert "album" not in r["fields"]

    good = tmp_path / "good.mp3"
    _make_mp3(good, "Blue Christmas", "Elvis Presley")
    r = ap.fix_tags(good, "Blue Christmas.mp3")
    assert r["source"] == "tags" and _tags(good) == ("Blue Christmas", "Elvis Presley")
    assert set(r["fields"]) == {"musicbrainz_trackid"}


def test_fix_tags_unreachable_changes_nothing(tmp_path, monkeypatch):
    def boom(*a):
        raise ap.MBError("down")
    monkeypatch.setattr(ap, "lookup", boom)
    p = tmp_path / "x.mp3"
    _make_mp3(p, "Song (Official Video)", "Uploader")
    r = ap.fix_tags(p, "Artist - Song (Official Video).mp3")
    assert r["changed"] is False and "error" in r
    assert _tags(p) == ("Song (Official Video)", "Uploader")


def test_normalize_hits_target_and_keeps_backup(tmp_path, monkeypatch):
    monkeypatch.setenv("XLIGHT_IMPORT_TARGET_LUFS", "-11")
    p = tmp_path / "quiet.mp3"
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg not available")
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    "sine=frequency=220:duration=12,volume=0.05", "-c:a", "libmp3lame", "-b:a", "192k", str(p)], check=True)
    r = ap.normalize_in_place(p)
    assert r["changed"] and abs(r["after_lufs"] + 11) <= 1.0 and r["after_tp"] <= -0.9
    assert (tmp_path / "quiet.orig.mp3").exists()
    r2 = ap.normalize_in_place(p)          # already on target -> untouched
    assert r2["changed"] is False
