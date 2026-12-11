"""House style profile (fork addition).

A per-show JSON profile (``house_style.json``) that nudges the generator
toward how this show is usually sequenced by hand:

* Prop roles (phase 1): ``featured`` props get their own 08_HERO group,
  ``ensemble`` props are only driven as groups (never as heroes), and
  ``extra_groups`` adds families the auto-grouper misses. ``prop_shapes``
  overrides a group's shape (e.g. Custom snowflakes are radial, not outline)
  so the variant scorer's prop-suitability check sees the real shape.
* Effects by shape (phase 2): ``effects_by_shape`` / ``prop_effects`` give
  relative weights per base effect. The rotation engine blends that into the
  variant score, then makes a seeded weighted-random pick among the
  near-top candidates instead of always taking the argmax. The seed includes
  ``GenerationConfig.variation_seed``, so a reroll changes the picks.

Where the profile lives: ``$XLIGHT_HOUSE_STYLE`` (a path, or off/0/false to
disable), else ``$XLIGHT_LAYOUT_DIR/house_style.json``. With no profile
nothing changes: grouping and rotation behave exactly like upstream.
"""
from __future__ import annotations

import json
import logging
import math
import os
import random
import re
import zlib
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

_OFF_VALUES = {"0", "off", "false", "no", "none", "disabled"}


@dataclass
class HouseStyle:
    path: Path | None = None
    featured: list[str] = field(default_factory=list)
    ensemble: list[str] = field(default_factory=list)
    prop_shapes: dict[str, str] = field(default_factory=dict)
    extra_groups: list[dict[str, Any]] = field(default_factory=list)
    # Props kept out of every power group (so no section/beat/whole-house
    # effects land on them), e.g. a singing-face prop that should only carry
    # its Faces effect. Vocal placements work on props directly, not groups.
    exclude_from_groups: list[str] = field(default_factory=list)
    effects_by_shape: dict[str, dict[str, float]] = field(default_factory=dict)
    prop_effects: dict[str, dict[str, float]] = field(default_factory=dict)
    # Share of the final score that comes from the house-style table (0-1).
    weight: float = 0.25
    # House-style score for an effect a table does not list (0-1).
    unlisted_score: float = 0.25
    # Weighted pick: candidates within `pick_window` of the top score are
    # eligible; weight = exp((score - top) / pick_temperature).
    pick_window: float = 0.20
    pick_temperature: float = 0.10

    @classmethod
    def from_dict(cls, data: dict[str, Any], path: Path | None = None) -> "HouseStyle":
        roles = data.get("roles", {}) or {}
        rotation = data.get("rotation", {}) or {}
        return cls(
            path=path,
            featured=list(roles.get("featured", [])),
            ensemble=list(roles.get("ensemble", [])),
            prop_shapes=dict(data.get("prop_shapes", {}) or {}),
            extra_groups=list(data.get("extra_groups", []) or []),
            exclude_from_groups=list(data.get("exclude_from_groups", []) or []),
            effects_by_shape={k: dict(v) for k, v in (data.get("effects_by_shape", {}) or {}).items()},
            prop_effects={k: dict(v) for k, v in (data.get("prop_effects", {}) or {}).items()},
            weight=float(rotation.get("weight", 0.25)),
            unlisted_score=float(rotation.get("unlisted_score", 0.25)),
            pick_window=float(rotation.get("pick_window", 0.20)),
            pick_temperature=float(rotation.get("pick_temperature", 0.10)),
        )

    # ── matching helpers ────────────────────────────────────────────────
    @staticmethod
    def matches(name: str, patterns: list[str]) -> bool:
        return any(fnmatchcase(name, p) for p in patterns)

    def shape_for_prop(self, name: str) -> str | None:
        for pattern, shape in self.prop_shapes.items():
            if fnmatchcase(name, pattern):
                return shape
        return None

    def shape_override(self, members: list[str]) -> str | None:
        """Shape shared by every member per ``prop_shapes``, else None."""
        shapes = {self.shape_for_prop(m) for m in members}
        if len(shapes) == 1 and None not in shapes:
            return shapes.pop()
        return None

    def effect_table(self, group: Any) -> dict[str, float] | None:
        members = list(getattr(group, "members", []) or [])
        if len(members) == 1:
            for pattern, table in self.prop_effects.items():
                if fnmatchcase(members[0], pattern):
                    return table
        shape = self.shape_override(members) or getattr(group, "prop_type", None)
        return self.effects_by_shape.get(shape or "")

    # ── phase 2: scoring and picking ────────────────────────────────────
    def house_effects(self, group: Any, min_share: float = 0.5) -> set[str]:
        """Base effects this group's table rates at >= ``min_share`` of its
        top weight (the core house effects, kept eligible under
        focused_vocabulary working sets)."""
        table = self.effect_table(group) or {}
        top = max(table.values(), default=0) or 1.0
        return {e for e, w in table.items() if w / top >= min_share}

    def score(self, base_effect: str, group: Any) -> float | None:
        """House-style fit of ``base_effect`` on ``group`` (0-1), or None if
        the profile has no table for this group (leave scores untouched)."""
        table = self.effect_table(group)
        if not table:
            return None
        top = max(table.values()) or 1.0
        w = table.get(base_effect)
        return (w / top) if w is not None else self.unlisted_score

    def blend(self, results: list[tuple], group: Any) -> list[tuple]:
        """Blend the house-style score into scored (variant, score, breakdown)
        results and re-sort descending."""
        if not results or self.weight <= 0:
            return results
        out = []
        for v, s, b in results:
            hs = self.score(v.base_effect, group)
            if hs is None:
                return results
            nb = dict(b)
            nb["house_style"] = hs
            out.append((v, s * (1.0 - self.weight) + hs * self.weight, nb))
        out.sort(key=lambda x: x[1], reverse=True)
        return out

    def pick(self, results: list[tuple], seed_key: str) -> tuple:
        """Seeded weighted-random pick among near-top results (sorted desc)."""
        top = results[0][1]
        floor = max(top - self.pick_window, min(0.3, top))
        candidates = [r for r in results if r[1] >= floor] or [results[0]]
        if len(candidates) == 1:
            return candidates[0]
        t = max(self.pick_temperature, 1e-6)
        weights = [math.exp((r[1] - top) / t) for r in candidates]
        rng = random.Random(zlib.crc32(seed_key.encode("utf-8")))
        return rng.choices(candidates, weights=weights, k=1)[0]


# ── loading ─────────────────────────────────────────────────────────────

_cache: dict[str, tuple[float, HouseStyle]] = {}


def house_style_path() -> Path | None:
    env = os.environ.get("XLIGHT_HOUSE_STYLE", "").strip()
    if env.lower() in _OFF_VALUES:
        return None
    if env:
        return Path(env)
    layout_dir = os.environ.get("XLIGHT_LAYOUT_DIR", "").strip()
    return Path(layout_dir) / "house_style.json" if layout_dir else None


def load_house_style(path: str | Path | None = None) -> HouseStyle | None:
    """Load (and cache by mtime) the house style profile, or None."""
    p = Path(path) if path else house_style_path()
    if p is None or not p.is_file():
        return None
    try:
        mtime = p.stat().st_mtime
        cached = _cache.get(str(p))
        if cached and cached[0] == mtime:
            return cached[1]
        style = HouseStyle.from_dict(json.loads(p.read_text(encoding="utf-8")), path=p)
        _cache[str(p)] = (mtime, style)
        log.info("house style loaded from %s", p)
        return style
    except Exception as e:  # a broken profile must never break generation
        log.warning("house style %s ignored: %s", p, e)
        return None


# ── phase 1: prop roles applied to power groups ─────────────────────────

def _label(name: str) -> str:
    return re.sub(r"[^\w]", "_", name)


def apply_to_groups(groups: list, props: list, style: HouseStyle | None = None) -> list:
    """Apply prop roles, extra groups and shape overrides to power groups."""
    style = style if style is not None else load_house_style()
    if style is None:
        return groups

    from src.grouper.grouper import PowerGroup
    from src.grouper.layout import dominant_prop_type

    # Excluded props leave every group first, and are never added back below.
    if style.exclude_from_groups:
        for g in groups:
            g.members = [m for m in g.members if not style.matches(m, style.exclude_from_groups)]
        groups = [g for g in groups if g.members]
        props = [p for p in props if not style.matches(p.name, style.exclude_from_groups)]

    by_name = {p.name: p for p in props}
    names = [p.name for p in props]

    # Ensemble props are never heroes.
    if style.ensemble:
        for g in groups:
            if g.tier == 8:
                g.members = [m for m in g.members if not style.matches(m, style.ensemble)]
        groups = [g for g in groups if g.members]

    existing = {g.name for g in groups}
    solo_heroes = {g.members[0] for g in groups if g.tier == 8 and len(g.members) == 1}

    # Featured props each get a solo hero group.
    for n in names:
        if n in solo_heroes or not style.matches(n, style.featured):
            continue
        gname = f"08_HERO_{_label(n)}"
        if gname in existing:
            continue
        groups.append(PowerGroup(name=gname, tier=8, members=[n],
                                 prop_type=dominant_prop_type([by_name[n]])))
        existing.add(gname)

    # Extra groups the auto-grouper misses.
    for spec in style.extra_groups:
        gname = spec.get("name")
        if not gname or gname in existing:
            continue
        members = [n for n in names if style.matches(n, list(spec.get("members", [])))]
        if len(members) < int(spec.get("min_members", 2)):
            continue
        groups.append(PowerGroup(name=gname, tier=int(spec.get("tier", 6)), members=members,
                                 prop_type=dominant_prop_type([by_name[m] for m in members])))
        existing.add(gname)

    # Shape overrides (all members must agree), rotation tiers 5-8 only:
    # tiers 1-4 are canvases/partitions and keep the grouper's own shape.
    for g in groups:
        if g.tier < 5:
            continue
        shape = style.shape_override(g.members)
        if shape:
            g.prop_type = shape

    return groups
