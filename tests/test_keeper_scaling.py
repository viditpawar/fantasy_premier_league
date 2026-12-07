"""Keepers' 60-minute chances scaled per club-match (audit R7's keeper candidate)."""

import numpy as np
import pandas as pd

from fpl_nexus.simulate import engine
from fpl_nexus.simulate.lineup_check import keeper_summary


def frame():
    rows = [  # fixture, club, position, p_none, p_short, p_full
        (1, 10, 1, 0.02, 0.03, 0.95), (1, 10, 1, 0.80, 0.10, 0.10),     # sum 1.05: scaled down
        (1, 20, 1, 0.02, 0.08, 0.90), (1, 20, 1, 0.94, 0.04, 0.02),     # sum 0.92: scaled up, short capped
        (2, 30, 1, 0.70, 0.10, 0.20), (2, 30, 1, 0.80, 0.10, 0.10),     # sum 0.30: missing data, left alone
        (1, 10, 3, 0.10, 0.10, 0.80),                                  # a defender: untouched
    ]
    return pd.DataFrame(rows, columns=["fixture", "club", "position", "p_none", "p_short", "p_full"],
                        index=[101, 102, 201, 202, 301, 302, 103])


def test_keepers_sum_to_the_target_and_each_keeps_three_chances_summing_to_one():
    p = frame()
    q = engine.scale_keepers(p, total=0.99)
    assert abs(q.loc[[101, 102], "p_full"].sum() - 0.99) < 1e-12
    assert abs(q.loc[[201, 202], "p_full"].sum() - 0.99) < 1e-12
    assert np.allclose(q[["p_none", "p_short", "p_full"]].sum(axis=1), 1.0)
    assert q.loc[201, "p_short"] == 1 - q.loc[201, "p_full"] < 0.08      # capped so the three still sum to one
    assert q.loc[201, "p_none"] == 0.0 and q.loc[202, "p_short"] == 0.04
    assert q.loc[101, "p_full"] / q.loc[102, "p_full"] == 0.95 / 0.10     # proportional
    assert q.loc[[301, 302, 103]].equals(p.loc[[301, 302, 103]])         # low sums and outfield players untouched
    assert p.loc[101, "p_full"] == 0.95                                   # the input is not modified


def test_scaled_keepers_are_the_adopted_default():
    assert engine.KEEPERS == "scaled" and engine.KEEPER_TOTAL == 0.99


def test_systematic_sampling_fields_one_minus_the_sum_without_a_keeper():
    rng = np.random.default_rng(0)
    for chances in (np.array([0.9, 0.05]), np.array([0.95, 0.12])):
        picked = engine.systematic(chances, 20_000, rng).sum(axis=0)
        assert abs(np.mean(picked == 0) - max(0.0, 1 - chances.sum())) < 0.006
        assert abs(np.mean(picked == 2) - max(0.0, chances.sum() - 1)) < 0.006


def test_keeper_summary_scores_both_versions_on_the_same_outcomes():
    raw = [np.array([0.9, 0.05]), np.array([0.95, 0.12])]
    scaled = [c * 0.99 / c.sum() for c in raw]
    played = [np.array([True, False]), np.array([False, True])]
    out = keeper_summary(raw, scaled, played)
    assert out["club_matches"] == 2 and out["observed_no_keeper"] == 0.0
    assert out["raw"]["no_keeper"] == round((0.05 + 0.0) / 2, 4) and out["raw"]["two_keepers"] == round(0.07 / 2, 4)
    assert out["scaled"]["two_keepers"] == 0.0 and out["scaled"]["no_keeper"] == 0.01
    expected = np.mean((np.concatenate(raw) - np.array([1, 0, 0, 1])) ** 2)
    assert out["raw"]["brier"] == round(float(expected), 5)
