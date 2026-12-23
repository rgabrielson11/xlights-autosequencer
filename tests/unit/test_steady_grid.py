"""Tests for src/analyzer/steady_grid.py."""
import numpy as np

from src.analyzer.steady_grid import fit_constant, grid_score

MS = 5.8


def _env(period, phase, seconds=200):
    e = np.full(int(seconds * 1000 / MS), 0.05)
    at = (np.arange(phase, seconds * 1000 - 50, period) / MS).astype(int)
    e[at] = 1.0
    e[at + 1] = 0.6
    return e


def test_finds_exact_tempo_from_a_drifting_guess():
    env = _env(60000 / 130, 58)
    score, period, phase = fit_constant(env, MS, 464.0)
    assert abs(60000 / period - 130) < 0.02 and abs(phase - 58) < 15
    assert score > 5 * grid_score(env, MS, np.arange(58, 199_000, 464.0))
