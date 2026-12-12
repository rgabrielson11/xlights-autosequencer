"""Re-time synced (LRC) lyric lines against what is actually sung (fork addition).

Lyrics providers often return LRC timed for a different recording of the
same song (another artist's cover, a longer edit). The old guard only threw
LRC away when it ran past the end of the song, so a same-length-ish but
differently-timed LRC was used as-is and every lyric-driven feature (timing
track, line-start effect changes, verse/chorus split, lyric pictures) landed
seconds off.

This aligns the LRC words to the free transcription's timed words (WhisperX
or the remote Whisper server) with a monotonic sequence match, then:
  * a line with matched words starts at its first matched word (backed off
    a little when that word is not the line's first),
  * a line with no matched words is placed between its re-timed neighbors in
    proportion to its original LRC spacing,
  * lines stay in order and at least MIN_LINE_GAP_MS apart.
Lines the singer never sings in this recording therefore get squeezed between
neighbors instead of drifting.
"""
from __future__ import annotations

import difflib
import re
from typing import Iterable

from src.log import get_logger

log = get_logger("xlight.lyric_retime")

MIN_MATCHED_LINE_SHARE = 0.4   # below this the match is too weak to trust
WORD_BACKOFF_MS = 300          # per unmatched leading word
MIN_LINE_GAP_MS = 250


def _tokens(text: str) -> list[str]:
    return re.sub(r"[^a-z0-9'\s]", " ", (text or "").lower()).replace("'", "").split()


def retime_lines(
    lines: list[tuple[int, str]],
    heard_words: Iterable,
    duration_ms: int,
) -> tuple[list[tuple[int, str]], dict]:
    """Return ``(retimed_lines, report)``; unchanged lines when the match is weak.

    ``heard_words`` are objects with ``label``/``start_ms`` (WordMark) or
    dicts with those keys.
    """
    heard = []
    for w in heard_words:
        label = w.get("label") if isinstance(w, dict) else getattr(w, "label", "")
        start = w.get("start_ms") if isinstance(w, dict) else getattr(w, "start_ms", None)
        toks = _tokens(label)
        if toks and start is not None:
            heard.append((toks[0], int(start)))
    report = {"applied": False, "lines": len(lines), "matched_lines": 0, "median_shift_ms": 0}
    if len(lines) < 2 or len(heard) < 8:
        return lines, report

    lrc_tokens: list[str] = []
    owner: list[tuple[int, int]] = []  # (line index, word index within line)
    for li, (_t, text) in enumerate(lines):
        for wi, tok in enumerate(_tokens(text)):
            lrc_tokens.append(tok)
            owner.append((li, wi))
    sm = difflib.SequenceMatcher(None, lrc_tokens, [h[0] for h in heard], autojunk=False)
    first_match: dict[int, tuple[int, int]] = {}  # line -> (word index, heard ms)
    for a, b, size in sm.get_matching_blocks():
        for k in range(size):
            li, wi = owner[a + k]
            if li not in first_match:
                first_match[li] = (wi, heard[b + k][1])

    report["matched_lines"] = len(first_match)
    if len(first_match) < max(2, MIN_MATCHED_LINE_SHARE * len(lines)):
        log.info("lyric retime: only %d/%d lines matched the audio; keeping LRC timing",
                 len(first_match), len(lines))
        return lines, report

    new_t: list[int | None] = [None] * len(lines)
    for li, (wi, ms) in first_match.items():
        new_t[li] = max(0, ms - wi * WORD_BACKOFF_MS)

    # Fill unmatched lines between matched neighbors, keeping LRC proportions.
    orig = [t for t, _ in lines]
    known = [i for i, t in enumerate(new_t) if t is not None]
    for i in range(len(lines)):
        if new_t[i] is not None:
            continue
        prev = max((k for k in known if k < i), default=None)
        nxt = min((k for k in known if k > i), default=None)
        if prev is not None and nxt is not None:
            span_o = max(1, orig[nxt] - orig[prev])
            frac = (orig[i] - orig[prev]) / span_o
            new_t[i] = int(new_t[prev] + frac * (new_t[nxt] - new_t[prev]))
        elif prev is not None:
            new_t[i] = new_t[prev] + (orig[i] - orig[prev])
        else:
            new_t[i] = max(0, new_t[nxt] - (orig[nxt] - orig[i]))

    out: list[tuple[int, str]] = []
    last = -MIN_LINE_GAP_MS
    for (t_o, text), t in zip(lines, new_t):
        t = max(int(t), last + MIN_LINE_GAP_MS)
        t = min(t, max(0, duration_ms - MIN_LINE_GAP_MS))
        out.append((t, text))
        last = t

    shifts = sorted(abs(n - o) for (n, _), o in zip(out, orig))
    report.update(applied=True, median_shift_ms=shifts[len(shifts) // 2])
    log.info("lyric retime: %d/%d lines matched, median shift %dms",
             len(first_match), len(lines), report["median_shift_ms"])
    return out, report
