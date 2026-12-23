"""Replace a drifting beat track with one that fits the audio (fork addition).

Studio tracks usually run at one exact tempo, but the per-algorithm beat
trackers wander, skip or sit off the drum hits, and often only start when the
drums do. This fits a constant tempo and phase to the onsets of the whole mix.
Where that explains the audio clearly better, beats, bars, half-bars and eighth
notes are rebuilt on it for the full length of the song. Recordings that really
do vary in tempo get a tracked grid around the fitted tempo instead.

Runs on every load of an analysis; the fit is cached beside the stems as
``<stem>_grid.json``. XLIGHT_STEADY_GRID=off disables.
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path

import numpy as np

logger = logging.getLogger(__name__)

VERSION = 6
_SR, _HOP = 22050, 128
_MS = _HOP * 1000 / _SR
MIN_GAIN = 1.08            # a new grid must fit at least this much better


def _flux(y: np.ndarray) -> np.ndarray:
    import librosa
    full = librosa.onset.onset_strength(y=y, sr=_SR, hop_length=_HOP, fmax=8000)
    low = librosa.onset.onset_strength(y=y, sr=_SR, hop_length=_HOP, fmax=180, n_mels=16)
    return sum(np.minimum(e / max(1e-9, np.percentile(e, 99)), 1.0) for e in (full, low))


def fit_constant(env: np.ndarray, ms: float, period: float) -> tuple[float, float, float]:
    """(score, period_ms, phase_ms) of the best constant grid within 6% of period."""
    t, mean = np.arange(len(env)) * ms, max(1e-9, float(env.mean()))
    score = lambda p, ph: float(np.interp(np.arange(ph, t[-1], p), t, env).mean()) / mean
    best = (0.0, period, 0.0)
    # An error of d ms per beat adds up over the song, so step the period finely
    # enough that the last beat moves by no more than ~25 ms between tries.
    step = 25.0 * period / max(1.0, t[-1])
    idx = np.arange(int(t[-1] / (period * 0.94)) + 2)
    for p in np.arange(period * 0.94, period * 1.06, step):
        base = idx * p
        for ph in np.arange(0, p, 12):
            at = ((base + ph) / ms).astype(int)
            s = float(env[at[at < len(env)]].mean()) / mean
            if s > best[0]:
                best = (s, float(p), float(ph))
    for step_p, step_ph in ((step / 4, 4), (step / 16, 2)):
        _, p0, ph0 = best
        for p in np.arange(p0 - 6 * step_p, p0 + 6 * step_p, step_p):
            for ph in np.arange(ph0 - 4 * step_ph, ph0 + 4 * step_ph + 1, step_ph):
                s = score(p, max(0.0, ph))
                if s > best[0]:
                    best = (s, float(p), float(max(0.0, ph)))
    return best


def grid_score(env: np.ndarray, ms: float, beats) -> float:
    b = np.asarray([x for x in beats if x < len(env) * ms], dtype=float)
    return float(np.interp(b, np.arange(len(env)) * ms, env).mean()) / max(1e-9, float(env.mean())) if len(b) else 0.0


def on_the_kick(audio_path: Path, grid: np.ndarray) -> np.ndarray:
    """Dance tracks can fit better half a beat late (off-beat stabs): follow the kick drum."""
    import librosa
    stem = audio_path.parent / audio_path.stem / "stems" / "drums.mp3"
    if not stem.is_file() or len(grid) < 16:
        return grid
    y = librosa.load(str(stem), sr=_SR, mono=True)[0]
    env = librosa.onset.onset_strength(y=y, sr=_SR, hop_length=_HOP, fmax=150, n_mels=12)
    env = np.minimum(env / max(1e-9, np.percentile(env, 99)), 1.0)
    half = float(np.median(np.diff(grid))) / 2
    if grid_score(env, _MS, grid + half) > 1.25 * grid_score(env, _MS, grid):
        moved = grid - half
        return np.concatenate([moved[moved >= 0], [grid[-1] + half]])
    return grid


def downbeat_phase(y: np.ndarray, beats: np.ndarray) -> int:
    """Which of the four beats starts the bar: where harmony and level change."""
    import librosa
    hop = 512
    fr = np.clip((beats * _SR / 1000 / hop).astype(int), 0, len(y) // hop)
    chroma = librosa.feature.chroma_stft(y=y, sr=_SR, hop_length=hop)
    rms = librosa.feature.rms(y=y, hop_length=hop)[0]
    votes, jumps = np.zeros(4), []
    for i in range(4, len(fr) - 4):
        a, b, c = fr[i - 2], fr[i], fr[i + 2]
        if not a < b < c or c > chroma.shape[1]:
            continue
        u, v = chroma[:, a:b].mean(1), chroma[:, b:c].mean(1)
        votes[i % 4] += 1 - float(u @ v) / max(1e-9, float(np.linalg.norm(u) * np.linalg.norm(v)))
        lo, hi = float(rms[fr[i - 4]:b].mean()), float(rms[b:fr[i + 4]].mean())
        jumps.append((abs(hi - lo), i))
    # The song's biggest level changes (drops, breakdowns, the band coming in)
    # fall on the one; let each distinct one vote strongly.
    votes = votes / max(1e-9, votes.max())
    picked: list[int] = []
    for d, i in sorted(jumps, reverse=True):
        if len(picked) >= 6 or d < 0.15 * float(rms.max()):
            break
        if all(abs(i - j) > 12 for j in picked):
            picked.append(i)
            votes[i % 4] += 0.5
    return int(np.argmax(votes))


def compute(audio_path: Path, beats: list[int]) -> dict:
    import librosa
    y = librosa.load(str(audio_path), sr=_SR, mono=True)[0]
    env = _flux(y)
    period = float(np.median(np.diff(beats)))
    now = grid_score(env, _MS, beats)
    s, p, ph = fit_constant(env, _MS, period)
    fixed = np.arange(ph, len(env) * _MS, p)
    # Tempo really constant? Each window's own best shift must stay near zero.
    shifts, t = [], np.arange(len(env)) * _MS
    for a in np.arange(0, t[-1] - 15_000, 15_000):
        w = fixed[(fixed >= a) & (fixed < a + 15_000)]
        off = np.arange(-150, 151, 10)
        v = [float(np.interp(w + o, t, env).mean()) for o in off]
        if max(v) > 1.6 * env.mean():
            shifts.append(abs(int(off[int(np.argmax(v))])))
    steady = len(shifts) >= 3 and sum(x <= 30 for x in shifts) >= 0.7 * len(shifts)
    kind, grid, best = "constant", fixed, s
    if not steady or s < 1.6:
        _, fr = librosa.beat.beat_track(onset_envelope=env, sr=_SR, hop_length=_HOP, start_bpm=60000 / p,
                                        tightness=600, trim=False)
        tracked = np.asarray(fr, dtype=float) * _MS
        ts = grid_score(env, _MS, tracked)
        if len(tracked) > 16 and ts > 1.15 * best:
            kind, best = "tracked", ts
            head = np.arange(tracked[0] - p, 0, -p)[::-1]
            tail = np.arange(tracked[-1] + p, len(env) * _MS, p)
            grid = np.concatenate([head, tracked, tail])
    grid = on_the_kick(audio_path, np.asarray(grid, dtype=float))
    out = {"version": VERSION, "score_before": round(now, 3), "score": round(best, 3), "bpm": round(60000 / p, 3),
           "kind": kind, "steady": bool(steady), "beats": None}
    if best >= MIN_GAIN * now or (steady and kind == "constant" and best >= now):
        out["beats"] = [int(round(b)) for b in grid]
        out["downbeat"] = downbeat_phase(y, np.asarray(grid))
    return out


def apply_steady_grid(result, audio_path) -> None:
    """Rebuild result.beats/bars/half_bars/eighth_notes in place. Never raises."""
    if os.environ.get("XLIGHT_STEADY_GRID", "on").strip().lower() in ("0", "off", "false", "no"):
        return
    try:
        src = Path(audio_path)
        if not result.beats or len(result.beats.marks) < 16 or not src.is_file():
            return
        cache = src.parent / src.stem / f"{src.stem}_grid.json"
        fit = None
        if cache.is_file():
            fit = json.loads(cache.read_text(encoding="utf-8"))
            if fit.get("version") != VERSION or fit.get("hash") != result.source_hash:
                fit = None
        if fit is None:
            fit = compute(src, [m.time_ms for m in result.beats.marks])
            fit["hash"] = result.source_hash
            if cache.parent.is_dir():
                cache.write_text(json.dumps(fit), encoding="utf-8")
            logger.info("steady grid %s: %s", src.stem, {k: v for k, v in fit.items() if k != "beats"})
        if not fit.get("beats"):
            return
        from src.analyzer.orchestrator import _derive_eighth_notes
        from src.analyzer.result import TimingMark, TimingTrack
        phase = int(fit.get("downbeat", 0))
        marks = [TimingMark(time_ms=t, confidence=1.0, label=str((i - phase) % 4 + 1)) for i, t in enumerate(fit["beats"])]

        def track(name, kind, ms):
            return TimingTrack(name=name, algorithm_name="steady_grid", element_type=kind, marks=ms,
                               quality_score=1.0, stem_source="full_mix")

        copy = lambda want: [TimingMark(time_ms=m.time_ms, confidence=1.0, label=m.label) for m in marks if m.label in want]
        result.beats = track("steady_beats", "beat", marks)
        result.bars = track("steady_bars", "bar", copy(("1",)))
        result.half_bars = track("half_bars", "half_bar", copy(("1", "3")))
        result.eighth_notes = track("eighth_notes", "eighth_note", _derive_eighth_notes(result.beats))
        result.estimated_bpm = float(fit["bpm"])
    except Exception as e:
        logger.warning("steady grid skipped for %s: %s", audio_path, e)
