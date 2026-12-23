"""Fork: prepare imported audio -- loudness normalization and tag cleanup.

Runs on the app's stored copy of a song (state dir), right after import:

1. Loudness: EBU R128 measurement, then plain gain + peak limiter (never
   loudnorm's own processing, which can mute a second or more) to XLIGHT_IMPORT_TARGET_LUFS
   (default -11, matching Robert's existing show audio) with a -1 dBTP ceiling.
   Songs already within 1 LU of the target with a safe peak are left alone.
   The file keeps its name and format; the untouched original is kept beside
   it as "<name>.orig<ext>". Tags and cover art are carried over.
2. Tags: MusicBrainz recording search by the existing title/artist tags, or
   by the filename with junk like "(Official Video)" and track numbers
   stripped. A match (score >= 90, title similar) fills title, artist, album,
   with the MusicBrainz track id (album/year are left alone: search
   results mostly point at compilations); with no match, missing title/artist are
   filled from the cleaned filename.

Env: XLIGHT_IMPORT_NORMALIZE=off, XLIGHT_IMPORT_FIX_TAGS=off, XLIGHT_IMPORT_TARGET_LUFS.
Failures never block an import; they are recorded in the returned report.
"""
from __future__ import annotations

import difflib
import json
import logging
import os
import re
import shutil
import subprocess
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

TRUE_PEAK = -1.0
# MP3 encoding overshoots the limiter by ~0.5 dB, so aim MP3s lower.
TRUE_PEAK_MP3 = -1.5
TOLERANCE_LU = 1.0
_UA = "xlights-autosequencer-fork/1.0 ( rgabrielson11@users.noreply.github.com )"


def _on(name: str) -> bool:
    return os.environ.get(name, "on").strip().lower() not in ("0", "off", "false", "no")


def target_lufs() -> float:
    try:
        return float(os.environ.get("XLIGHT_IMPORT_TARGET_LUFS", "-11"))
    except ValueError:
        return -11.0


# ---------------------------------------------------------------- loudness
def measure(path: Path) -> dict:
    """Integrated loudness / true peak / LRA / threshold via loudnorm pass 1."""
    cmd = ["ffmpeg", "-hide_banner", "-nostats", "-i", str(path),
           "-af", f"loudnorm=I={target_lufs()}:TP={TRUE_PEAK}:LRA=11:print_format=json",
           "-f", "null", "-"]
    err = subprocess.run(cmd, capture_output=True, text=True, timeout=600).stderr
    m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", err, re.S)
    if not m:
        raise RuntimeError("loudnorm measurement failed")
    d = json.loads(m.group(0))
    return {k: float(d[k]) for k in ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset")}


def _probe(path: Path) -> dict:
    out = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_streams",
                          "-show_format", str(path)], capture_output=True, text=True, timeout=60).stdout
    d = json.loads(out or "{}")
    a = next((s for s in d.get("streams", []) if s.get("codec_type") == "audio"), {})
    return {"codec": a.get("codec_name"), "sample_rate": a.get("sample_rate"),
            "bit_rate": a.get("bit_rate") or d.get("format", {}).get("bit_rate"),
            "sample_fmt": a.get("sample_fmt")}


def _codec_args(path: Path, info: dict) -> list[str]:
    ext = path.suffix.lower()
    if ext == ".mp3":
        br = int(info.get("bit_rate") or 320000)
        br = max(192, min(320, round(br / 1000 / 32) * 32))
        return ["-c:a", "libmp3lame", "-b:a", f"{br}k", "-id3v2_version", "3", "-write_id3v1", "1"]
    if ext == ".flac":
        return ["-c:a", "flac"]
    if ext in (".wav", ".aif", ".aiff"):
        pcm = {"s32": "pcm_s32le", "s32p": "pcm_s32le", "flt": "pcm_f32le", "fltp": "pcm_f32le"}
        codec = pcm.get(info.get("sample_fmt") or "", "pcm_s16le")
        if ext != ".wav":
            codec = codec.replace("le", "be")
        return ["-c:a", codec]
    raise ValueError(f"unsupported format {ext}")


def normalize_in_place(path: Path) -> dict:
    path = Path(path)
    target = target_lufs()
    before = measure(path)
    rep = {"target_lufs": target, "before_lufs": round(before["input_i"], 1),
           "before_tp": round(before["input_tp"], 1), "changed": False}
    if abs(before["input_i"] - target) <= TOLERANCE_LU and before["input_tp"] <= TRUE_PEAK + 0.5:
        return rep
    info = _probe(path)
    backup = path.with_name(f"{path.stem}.orig{path.suffix}")
    if not backup.exists():
        shutil.copy2(path, backup)
    src = backup  # always encode from the untouched original
    tmp = path.with_name(f"{path.stem}.normtmp{path.suffix}")
    tp = TRUE_PEAK_MP3 if path.suffix.lower() == ".mp3" else TRUE_PEAK

    rate = int(info.get("sample_rate") or 44100)

    def encode(gain: float) -> dict:
        # The limiter runs oversampled so peaks between samples are caught too.
        af = (f"volume={gain:.2f}dB,aresample={rate * 4},"
              f"alimiter=limit={10 ** (tp / 20):.4f}:attack=5:release=50:level=disabled,aresample={rate}")
        cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(src),
               "-map", "0:a:0", "-map", "0:v?", "-c:v", "copy", "-map_metadata", "0",
               "-af", af, "-ar", str(rate)] + _codec_args(path, info) + [str(tmp)]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
        if r.returncode != 0 or not tmp.exists():
            tmp.unlink(missing_ok=True)
            raise RuntimeError(f"ffmpeg normalize failed: {r.stderr.strip()[-300:]}")
        os.replace(tmp, path)
        return measure(path)

    original = measure(src)
    gain = target - original["input_i"]
    after = encode(gain)
    mode = "gain"
    if target - after["input_i"] > TOLERANCE_LU:     # the limiter took some back: push once more
        after = encode(gain + min(4.0, target - after["input_i"]))
        mode = "gain+limit"
    rep.update(changed=True, mode=mode, after_lufs=round(after["input_i"], 1),
               after_tp=round(after["input_tp"], 1), backup=str(backup))
    return rep


# ---------------------------------------------------------------- tags
_JUNK = re.compile(
    r"\s*[\(\[][^\)\]]*\b(official|lyrics?|lyric video|audio|video|hd|hq|visuali[sz]er|remaster(ed)?|"
    r"mv|music video|explicit|clean)\b[^\)\]]*[\)\]]", re.I)
_LEADING_NUM = re.compile(r"^\s*(disc\s*\d+\s*[-_.]\s*)?\d{1,3}\s*[-_. ]\s*", re.I)


def clean_name(stem: str) -> tuple[Optional[str], str]:
    """'Disc 01 - 14. Song - Artist (Official Video)' style names -> (artist, title) guess."""
    s = stem.replace("_", " ")
    s = _JUNK.sub("", s)
    s = re.sub(r"\s+", " ", s).strip(" -.")
    parts = [p.strip() for p in re.split(r"\s+[-–|｜]\s+", s) if p.strip()]
    if len(parts) >= 2:
        first = _LEADING_NUM.sub("", parts[0]).strip()
        return (first or None), " - ".join(parts[1:])
    return None, _LEADING_NUM.sub("", s).strip() or s


class MBError(Exception):
    """MusicBrainz could not be reached (as opposed to: no match)."""


_last_call = [0.0]


def _mb_get(url: str) -> dict:
    for attempt in range(4):
        wait = 1.1 - (time.time() - _last_call[0])     # MusicBrainz: <= 1 request/s
        if wait > 0:
            time.sleep(wait)
        _last_call[0] = time.time()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": _UA, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=15) as resp:
                return json.load(resp)
        except Exception as exc:  # 503 = rate limited; back off
            logger.info("musicbrainz attempt %d failed: %s", attempt + 1, exc)
            time.sleep(2.0 * (attempt + 1))
    raise MBError("MusicBrainz unavailable")


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def _sim(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, _norm(a), _norm(b)).ratio()


def _best_release(rec: dict) -> tuple[Optional[str], Optional[str]]:
    rels = rec.get("releases") or []
    def key(r):
        rg = r.get("release-group") or {}
        official = r.get("status") == "Official"
        album = rg.get("primary-type") == "Album" and not rg.get("secondary-types")
        return (not official, not album, r.get("date") or "9999")
    if not rels:
        return None, None
    r = sorted(rels, key=key)[0]
    date = rec.get("first-release-date") or r.get("date") or ""
    return r.get("title"), (date[:4] or None)


def lookup(title: str, artist: Optional[str]) -> Optional[dict]:
    q = f'recording:"{title}"' + (f' AND artist:"{artist}"' if artist else "")
    url = "https://musicbrainz.org/ws/2/recording/?" + urllib.parse.urlencode({"query": q, "fmt": "json", "limit": 10})
    d = _mb_get(url)
    best = None
    for rec in d.get("recordings", []):
        score = int(rec.get("score", 0))
        rec_artist = "".join((c.get("name", "") + c.get("joinphrase", "")) for c in rec.get("artist-credit", []))
        ts = _sim(rec.get("title", ""), title)
        as_ = _sim(rec_artist, artist) if artist else 1.0
        if score < 90 or ts < 0.8 or as_ < 0.6:
            continue
        rank = (score, ts + as_, len(rec.get("releases") or []))
        if best is None or rank > best[0]:
            best = (rank, rec, rec_artist)
    if best is None:
        return None
    _, rec, rec_artist = best
    album, year = _best_release(rec)
    return {"title": rec.get("title"), "artist": rec_artist, "album": album, "date": year,
            "musicbrainz_trackid": rec.get("id")}


def looks_junky(title: Optional[str], artist: Optional[str]) -> bool:
    """Tags typical of video rips: '(Lyrics)'/'(Official Video)' in the title,
    'Artist - Title' crammed into the title, or no title/artist at all."""
    if not title or not artist:
        return True
    return bool(_JUNK.search(title)) or bool(re.search(r"\s[-–|｜]\s", title))


def fix_tags(path: Path, filename: str) -> dict:
    """Conservative tag cleanup (see module docstring).

    - existing tags match a recording -> keep them, only fill missing album/date/MBID
    - existing tags look junky and the cleaned filename matches -> replace title/artist
    - no match -> only fill a missing title/artist from the cleaned filename
    """
    import mutagen
    f = mutagen.File(str(path), easy=True)
    if f is None:
        return {"changed": False, "error": "unreadable tags"}
    if f.tags is None:
        f.add_tags()
    cur_t = (f.get("title") or [None])[0]
    cur_a = (f.get("artist") or [None])[0]
    g_artist, g_title = clean_name(Path(filename).stem)
    junky = looks_junky(cur_t, cur_a)

    match, source = None, None
    try:
        if cur_t and not junky:
            match, source = lookup(cur_t, cur_a), "tags"
        if match is None and junky:
            for t, a in ((g_title, g_artist), (g_artist, g_title)):
                if t and a:
                    match, source = lookup(t, a), "filename"
                    if match:
                        break
    except MBError as exc:
        return {"changed": False, "matched": False, "error": str(exc)}

    new: dict[str, str] = {}
    if match and source == "filename":
        new.update(title=match["title"], artist=match["artist"])
    elif match is None:
        if not cur_t and g_title:
            new["title"] = g_title
        if not cur_a and g_artist:
            new["artist"] = g_artist
    if match:
        # Only the recording id: search results usually point album/date at a
        # compilation, and a wrong album is worse than none.
        for k in ("musicbrainz_trackid",):
            if match.get(k) and not (f.get(k) or [None])[0]:
                new[k] = match[k]

    changed = {}
    for k, v in new.items():
        try:
            old = (f.get(k) or [None])[0]
            if v and old != v:
                f[k] = [v]
                changed[k] = {"from": old, "to": v}
        except Exception:      # key not supported by this tag format
            continue
    if changed:
        f.save()
    return {"changed": bool(changed), "matched": bool(match), "source": source, "fields": changed}


# ---------------------------------------------------------------- entry
def prepare_import(path: Path, filename: str) -> dict:
    report: dict = {}
    if _on("XLIGHT_IMPORT_NORMALIZE"):
        try:
            report["loudness"] = normalize_in_place(Path(path))
        except Exception as exc:
            logger.warning("normalize failed for %s: %s", path, exc)
            report["loudness"] = {"error": str(exc)}
    if _on("XLIGHT_IMPORT_FIX_TAGS"):
        try:
            report["tags"] = fix_tags(Path(path), filename)
        except Exception as exc:
            logger.warning("tag fix failed for %s: %s", path, exc)
            report["tags"] = {"error": str(exc)}
    return report
