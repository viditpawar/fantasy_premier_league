"""Line-up sampling by position (audit R7 candidate): same chances per player, positions combined realistically."""

import numpy as np
import pandas as pd
import pytest

from fpl_nexus.simulate import engine


def club(full, positions, short=None):
    n = len(full)
    return pd.DataFrame({"club": [1] * n, "position": positions, "p_full": full,
                         "p_short": short if short is not None else [0.1] * n})


def previous_lineups(p, sims, rng):
    """The sampler as it was before the R7 option (keepers apart, outfield together), for comparison."""
    state = np.zeros((len(p), sims), dtype=np.int8)
    clubs, keepers = p["club"].to_numpy(), p["position"].to_numpy() == engine.GKP
    full, short = p["p_full"].to_numpy(), p["p_short"].to_numpy()
    rest = np.divide(short, 1 - full, out=np.zeros_like(short), where=(1 - full) > 1e-9)
    for c in pd.unique(clubs):
        for group in (np.flatnonzero((clubs == c) & keepers), np.flatnonzero((clubs == c) & ~keepers)):
            starts = engine.systematic(full[group], sims, rng)
            subs = engine.systematic(rest[group], sims, rng) & ~starts
            state[group] = np.where(starts, 2, np.where(subs, 1, 0))
    return state


def test_the_earlier_sampler_is_reproducible_and_the_default_is_the_adopted_one():
    p = club([0.9, 0.1, 0.8, 0.7, 0.6, 0.5, 0.9, 0.4], [1, 1, 2, 2, 2, 3, 3, 4])
    p = pd.concat([p, p.assign(club=2)], ignore_index=True)
    expected = previous_lineups(p, 300, np.random.default_rng(3))
    assert np.array_equal(engine.lineups(p, 300, np.random.default_rng(3), groups="outfield"), expected)
    assert engine.LINEUP_GROUPS == "ordered"
    assert np.array_equal(engine.lineups(p, 300, np.random.default_rng(3)),
                          engine.lineups(p, 300, np.random.default_rng(3), groups="ordered"))


def test_each_position_count_stays_within_the_floor_and_ceiling_of_its_chances():
    full = [0.95, 0.05, 0.9, 0.85, 0.8, 0.75, 0.3, 0.9, 0.7, 0.6, 0.5, 0.45, 0.6, 0.3]
    positions = [1, 1, 2, 2, 2, 2, 2, 3, 3, 3, 3, 3, 4, 4]
    p = club(full, positions)
    state = engine.lineups(p, 2000, np.random.default_rng(0), groups="position")
    for position in (2, 3, 4):
        rows = np.array(positions) == position
        total = sum(f for f, q in zip(full, positions) if q == position)
        counts = (state[rows] == 2).sum(axis=0)
        assert counts.min() >= np.floor(total) and counts.max() <= np.ceil(total)


def test_every_player_keeps_his_own_chances():
    full = [0.9, 0.8, 0.7, 0.6, 0.9, 0.5, 0.4, 0.6]
    short = [0.05, 0.1, 0.2, 0.3, 0.05, 0.3, 0.4, 0.3]
    p = club(full, [2, 2, 2, 2, 3, 3, 3, 4], short)
    state = engine.lineups(p, 40_000, np.random.default_rng(1), groups="position")
    assert np.allclose((state == 2).mean(axis=1), full, atol=0.01)
    assert np.allclose((state == 1).mean(axis=1), short, atol=0.01)


def test_an_unknown_grouping_is_refused():
    with pytest.raises(ValueError):
        engine.lineups(club([0.5], [2]), 10, np.random.default_rng(0), groups="formation")


def test_ordered_blocks_bound_each_position_and_keep_the_clubs_total():
    full = [0.95, 0.05, 0.9, 0.85, 0.8, 0.75, 0.3, 0.9, 0.7, 0.6, 0.5, 0.45, 0.6, 0.3]
    positions = np.array([1, 1, 2, 2, 2, 2, 2, 3, 3, 3, 3, 3, 4, 4])
    state = engine.lineups(club(full, positions), 3000, np.random.default_rng(0), groups="ordered")
    full = np.array(full)
    for rows in [positions == k for k in (2, 3, 4)] + [positions > 1]:
        counts = (state[rows] == 2).sum(axis=0)
        total = full[rows].sum()
        assert counts.min() >= np.floor(total) and counts.max() <= np.ceil(total)


def test_ordered_blocks_keep_every_players_chances():
    full = [0.9, 0.8, 0.7, 0.6, 0.9, 0.5, 0.4, 0.6]
    short = [0.05, 0.1, 0.2, 0.3, 0.05, 0.3, 0.4, 0.3]
    state = engine.lineups(club(full, [2, 2, 2, 2, 3, 3, 3, 4], short), 40_000, np.random.default_rng(2),
                           groups="ordered")
    assert np.allclose((state == 2).mean(axis=1), full, atol=0.01)
    assert np.allclose((state == 1).mean(axis=1), short, atol=0.01)


def test_the_line_up_check_measures_distance_and_impossible_draws():
    from fpl_nexus.simulate import lineup_check

    assert lineup_check.distance(np.array([1, 1, 2, 2]), np.array([1, 1, 2, 2])) == 0
    assert lineup_check.distance(np.array([0, 0]), np.array([3, 3])) == 1
    simulated = np.array([[1, 1], [4, 6], [4, 4], [2, 1]])      # second draw: 11 outfield players past 60
    observed = np.array([[1], [4], [4], [2]])
    out = lineup_check.summarize(simulated, observed)
    assert out["impossible"] == [0.5, 0.0] and out["club_matches"] == 1
    assert out["DEF"]["distance"] == 0.5 and out["distance_outfield_sum"] == 1.0
