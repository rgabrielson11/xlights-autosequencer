"""Lyric-driven verse/chorus structure refinement (fork addition).

Audio segmentation often returns long sections that each hold a whole
verse + chorus pass (common in strophic and older songs), and the
label-based classifier then calls every one of them "chorus" because they
all share one segmentino label. Timed (LRC) lyrics show the structure
directly: the chorus is the block of lines that repeats near-verbatim, and
the lines between choruses are verses (or a bridge when sung only once).

This pass:
  1. clusters lyric lines by fuzzy text similarity,
  2. finds the chorus block: the most-repeated 2-line window, grown line by
     line while at least two occurrences keep agreeing,
  3. turns the lyric timeline into chorus / non-chorus runs,
  4. splits sung sections where a run changes and relabels each piece,
  5. relabels an opening sung-role section that has no lyrics as intro.

Disable with XLIGHT_LYRIC_STRUCTURE=0.
"""
from __future__ import annotations

import copy
import difflib
import logging
import os
import re
from typing import Callable, Optional

log = logging.getLogger(__name__)

SUNG_ROLES = frozenset({"verse", "chorus", "pre_chorus", "post_chorus", "bridge", "climax"})
MIN_PIECE_MS = 4000   # never create a section shorter than this
MIN_RUN_MS = 6000     # lyric runs shorter than this merge into a neighbor
LEAD_MS = 250         # split this far before the first line of a run
LINE_SIM = 0.8        # SequenceMatcher ratio for "same line"


def enabled() -> bool:
    val = os.environ.get("XLIGHT_LYRIC_STRUCTURE", "1").strip().lower()
    return val not in ("0", "false", "no", "off")


def _norm(text: str) -> str:
    text = re.sub(r"[^a-z0-9\s]", " ", (text or "").lower())
    return re.sub(r"\s+", " ", text).strip()


def _similar(a: str, b: str) -> bool:
    if not a or not b:
        return False
    if a == b:
        return True
    return difflib.SequenceMatcher(None, a, b).ratio() >= LINE_SIM


def cluster_lines(texts: list[str]) -> list[int]:
    """Assign each line a cluster id; near-identical lines share an id."""
    reps: list[str] = []
    ids: list[int] = []
    for raw in texts:
        t = _norm(raw)
        for cid, rep in enumerate(reps):
            if _similar(t, rep):
                ids.append(cid)
                break
        else:
            reps.append(t)
            ids.append(len(reps) - 1)
    return ids


def find_chorus_lines(texts: list[str], ids: Optional[list[int]] = None) -> set[int]:
    """Return indices of lyric lines that belong to the chorus."""
    n = len(texts)
    if n < 4:
        return set()
    if ids is None:
        ids = cluster_lines(texts)

    windows: dict[tuple[int, int], list[int]] = {}
    for i in range(n - 1):
        key = (ids[i], ids[i + 1])
        if key[0] == key[1]:
            continue  # a line repeated back-to-back is not a chorus block
        occ = windows.setdefault(key, [])
        if not occ or i - occ[-1] >= 2:
            occ.append(i)
    candidates = [(k, v) for k, v in windows.items() if len(v) >= 2]
    if not candidates:
        return set()
    _key, occ = min(candidates, key=lambda kv: (-len(kv[1]), kv[1][0]))

    chorus: set[int] = set()
    for o in occ:
        chorus.update((o, o + 1))

    def grow(direction: int) -> None:
        active = list(occ)
        d = 2 if direction > 0 else -1
        while len(active) >= 2:
            groups: dict[int, list[int]] = {}
            blocked = 0
            live: list[int] = []
            for o in active:
                p = o + d
                if p in chorus:
                    continue  # ran into another chorus copy: just stops growing
                live.append(o)
                if p < 0 or p >= n:
                    blocked += 1  # ran out of song: counts as not agreeing
                    continue
                groups.setdefault(ids[p], []).append(o)
            active = live
            best = max(groups.values(), key=len, default=[])
            # Every still-active occurrence must agree, except that with 3+
            # occurrences one may differ (a varied last chorus). An occurrence
            # that ran out of song does not count as agreeing: otherwise a
            # verse that repeats verbatim after each chorus gets swallowed.
            if len(best) < 2:
                break
            if len(best) < len(active) and not (
                len(active) >= 3 and len(best) == len(active) - 1 and blocked == 0
            ):
                break
            for o in best:
                chorus.add(o + d)
            active = best
            d += direction

    grow(1)
    grow(-1)
    return chorus


def lyric_runs(lines: list[dict], chorus_idx: set[int], end_ms: int) -> list[dict]:
    """Group consecutive lines into chorus ('C') / non-chorus ('N') runs."""
    runs: list[dict] = []
    for i, line in enumerate(lines):
        kind = "C" if i in chorus_idx else "N"
        if runs and runs[-1]["kind"] == kind:
            runs[-1]["lines"].append(i)
        else:
            runs.append({"kind": kind, "start": int(line["t_ms"]), "end": 0, "lines": [i]})
    last = lines[-1]
    tail_end = int(last["t_ms"]) + int(last.get("duration_ms") or 0)
    for j, r in enumerate(runs):
        r["end"] = runs[j + 1]["start"] if j + 1 < len(runs) else min(end_ms, max(tail_end, r["start"] + 1))

    def coalesce() -> None:
        k = 0
        while k < len(runs) - 1:
            if runs[k]["kind"] == runs[k + 1]["kind"]:
                runs[k]["end"] = runs[k + 1]["end"]
                runs[k]["lines"] += runs[k + 1]["lines"]
                del runs[k + 1]
            else:
                k += 1

    while len(runs) > 1:
        short = [j for j, r in enumerate(runs) if r["end"] - r["start"] < MIN_RUN_MS]
        if not short:
            break
        j = short[0]
        r = runs[j]
        if j > 0:
            runs[j - 1]["end"] = r["end"]
            runs[j - 1]["lines"] += r["lines"]
        else:
            runs[1]["start"] = r["start"]
            runs[1]["lines"] = r["lines"] + runs[1]["lines"]
        del runs[j]
        coalesce()
    return runs


def _run_roles(runs: list[dict], ids: list[int]) -> list[str]:
    roles: list[str] = []
    for j, r in enumerate(runs):
        if r["kind"] == "C":
            roles.append("chorus")
            continue
        own = set(r["lines"])
        clusters = {ids[i] for i in own}
        repeated_elsewhere = any(ids[i] in clusters for i in range(len(ids)) if i not in own)
        chorus_before = any(x["kind"] == "C" for x in runs[:j])
        chorus_after = any(x["kind"] == "C" for x in runs[j + 1:])
        if not repeated_elsewhere and chorus_before and chorus_after:
            roles.append("bridge")
        else:
            roles.append("verse")
    return roles


def _pull_intro_boundary(
    sections: list[dict], vocal_start_ms: int, notes: list[str],
    reprofile: Optional[Callable[[dict], None]],
) -> list[dict]:
    """When singing starts near the END of the first section (too late to
    split it), move the first boundary back to the vocal start: the first
    section becomes the intro and the next section starts with the vocals."""
    if len(sections) < 2:
        return sections
    first, second = sections[0], sections[1]
    s_ms = int(round(first["start"] * 1000))
    e_ms = int(round(first["end"] * 1000))
    if not (s_ms + MIN_PIECE_MS <= vocal_start_ms < e_ms and e_ms - vocal_start_ms < MIN_PIECE_MS):
        return sections
    if second.get("role") not in SUNG_ROLES:
        return sections
    a, b = copy.deepcopy(first), copy.deepcopy(second)
    cut = round(vocal_start_ms / 1000.0, 3)
    a["end"] = cut
    a["duration"] = round(cut - a["start"], 3)
    a["role"] = "intro"
    a["role_confidence"] = 0.8
    a.pop("chorus_ssm_supported", None)
    b["start"] = cut
    b["duration"] = round(b["end"] - cut, 3)
    note = f"lyrics: vocals start at {cut:.2f}s — first boundary moved there (intro)"
    a.setdefault("boundary_refinements", []).append(note)
    b.setdefault("boundary_refinements", []).append(note)
    notes.append(note)
    if reprofile:
        reprofile(a)
        reprofile(b)
    return [a, b] + sections[2:]


def refine_roles_from_lyrics(
    sections: list[dict],
    lyric_lines: list[dict],
    *,
    reprofile: Optional[Callable[[dict], None]] = None,
) -> tuple[list[dict], list[str]]:
    """Split/relabel sections using lyric repetition.

    ``sections`` are story section dicts (start/end in seconds).
    ``lyric_lines`` are ``{t_ms, duration_ms, text}`` dicts in time order.
    ``reprofile`` (optional) rebuilds character/stems/lighting/fmt fields of
    a changed section in place.

    Returns ``(sections, notes)``; ``sections`` is unchanged when the lyrics
    give no usable structure.
    """
    lines = [l for l in lyric_lines if (l.get("text") or "").strip()]
    if len(lines) < 4 or not sections:
        return sections, []
    texts = [l["text"] for l in lines]
    ids = cluster_lines(texts)
    chorus_idx = find_chorus_lines(texts, ids)
    if not chorus_idx:
        return sections, []
    song_end_ms = int(round(sections[-1]["end"] * 1000))
    runs = lyric_runs(lines, chorus_idx, song_end_ms)
    if not any(r["kind"] == "N" for r in runs) or not any(r["kind"] == "C" for r in runs):
        return sections, []
    roles = _run_roles(runs, ids)
    spans = [(r["start"] - LEAD_MS, r["end"] - LEAD_MS) for r in runs]

    notes: list[str] = []
    sections = _pull_intro_boundary(sections, int(lines[0]["t_ms"]) - LEAD_MS, notes, reprofile)

    out: list[dict] = []
    for idx, sec in enumerate(sections):
        s_ms = int(round(sec["start"] * 1000))
        e_ms = int(round(sec["end"] * 1000))
        role = sec.get("role")
        has_lines = any(s_ms <= int(l["t_ms"]) < e_ms for l in lines)

        if idx == 0 and not has_lines and role in SUNG_ROLES:
            new = copy.deepcopy(sec)
            new["role"] = "intro"
            new["role_confidence"] = 0.8
            new.pop("chorus_ssm_supported", None)
            note = f"lyrics: no sung lines before {lines[0]['t_ms'] / 1000:.1f}s ({role}→intro)"
            new.setdefault("boundary_refinements", []).append(note)
            notes.append(note)
            if reprofile:
                reprofile(new)
            out.append(new)
            continue

        if role not in SUNG_ROLES or not has_lines:
            out.append(sec)
            continue

        cuts = [a for a, _b in spans[1:] if s_ms + MIN_PIECE_MS <= a <= e_ms - MIN_PIECE_MS]
        bounds = [s_ms] + cuts + [e_ms]
        pieces: list[list] = []
        for a, b in zip(bounds, bounds[1:]):
            best_role, best_ov = None, 0
            for (ra, rb), rr in zip(spans, roles):
                ov = min(b, rb) - max(a, ra)
                if ov > best_ov:
                    best_role, best_ov = rr, ov
            piece_role = best_role or role
            # Lyrics only say chorus vs not-chorus. Keep a finer non-chorus
            # label the classifier already gave (pre_chorus, bridge, ...).
            if piece_role != "chorus" and role != "chorus":
                piece_role = role
            if pieces and pieces[-1][2] == piece_role:
                pieces[-1][1] = b
            else:
                pieces.append([a, b, piece_role])

        if len(pieces) == 1 and pieces[0][2] == role:
            out.append(sec)
            continue

        for a, b, piece_role in pieces:
            new = copy.deepcopy(sec)
            new["start"] = round(a / 1000.0, 3)
            new["end"] = round(b / 1000.0, 3)
            new["duration"] = round((b - a) / 1000.0, 3)
            new["role"] = piece_role
            new["role_confidence"] = 0.8
            if piece_role == "chorus":
                new["chorus_ssm_supported"] = sec.get("chorus_ssm_supported", True)
            else:
                new.pop("chorus_ssm_supported", None)
            if len(pieces) > 1:
                note = f"lyrics: split {role} at {a / 1000:.2f}-{b / 1000:.2f}s → {piece_role}"
            else:
                note = f"lyrics: {role}→{piece_role}"
            new.setdefault("boundary_refinements", []).append(note)
            notes.append(note)
            if reprofile:
                reprofile(new)
            out.append(new)

    for i, sec in enumerate(out, start=1):
        sec["id"] = f"s{i:02d}"
    if notes:
        log.info("refine_roles_from_lyrics: %d changes (%d → %d sections)", len(notes), len(sections), len(out))
    return out, notes
