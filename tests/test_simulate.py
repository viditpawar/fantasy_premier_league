"""FPL Nexus phase 3: lineups, bonus ties, match invariants and summaries."""

import numpy as np
import pandas as pd
import pytest

from fpl_nexus.models.scoring import DEF, FWD, GKP, MID, RULES_2025
from fpl_nexus.simulate import bps, engine, report

SIMS = 20_000


def test_systematic_sampling_keeps_each_chance_and_the_count():
    rng = np.random.default_rng(1)
    chances = np.array([0.9, 0.5, 0.3, 0.3])
    picked = engine.systematic(chances, SIMS, rng)
    assert picked.mean(axis=1) == pytest.approx(chances, abs=0.015)
    assert (picked.sum(axis=0) == 2).all()   # the chances add to exactly two
    uneven = engine.systematic(np.array([0.9, 0.8, 0.8]), SIMS, rng)
    assert set(np.unique(uneven.sum(axis=0))) <= {2, 3}


def _club(club, fixture=1, team_rate=1.5, against_rate=1.2, players=None):
    players = players or [
        (GKP, 0.02, 0.01, 0.97, 0.0, 0.0), (GKP, 0.96, 0.02, 0.02, 0.0, 0.0),
        *[(DEF, 0.1, 0.1, 0.8, 0.03, 0.04)] * 5,
        *[(MID, 0.2, 0.3, 0.5, 0.08, 0.08)] * 6,
        *[(FWD, 0.3, 0.3, 0.4, 0.25, 0.08)] * 3,
    ]
    rows = []
    for position, p_none, p_short, p_full, goal_w, assist_w in players:
        row = {"fixture": fixture, "club": club, "position": position, "team_rate": team_rate,
               "against_rate": against_rate, "p_none": p_none, "p_short": p_short, "p_full": p_full,
               "m_full": 90.0, "m_short": 20.0, "goal_w": goal_w, "assist_w": assist_w,
               "save90": 3.0 if position == GKP else 0.0, "defensive90": 8.0 if position == DEF else 5.0,
               "dispersion": 6.0, "threshold": {DEF: 10, MID: 12, FWD: 12}.get(position, 0),
               "yellow90": 0.1, "red90": 0.0, "own_goals90": 0.0, "penalties_missed90": 0.0,
               "penalties_saved90": 0.0, "bps90": 8.0, "bps_noise": 4.0}
        row.update({f"bps_{term}": 0.0 for term in bps.TERMS})
        row.update(bps_short=3.0, bps_full=6.0, bps_goals=20.0, bps_assists=9.0, bps_clean_sheets=12.0)
        rows.append(row)
    return pd.DataFrame(rows)


def test_lineups_never_start_two_goalkeepers_and_keep_each_chance():
    club = _club(1)
    state = engine.lineups(club, SIMS, np.random.default_rng(2))
    keepers = (club["position"] == GKP).to_numpy()
    assert ((state[keepers] == 2).sum(axis=0) <= 1).all()
    for column, value in (("p_full", 2), ("p_short", 1), ("p_none", 0)):
        assert (state == value).mean(axis=1) == pytest.approx(club[column].to_numpy(), abs=0.015)
    starters = (state == 2).sum(axis=0)
    assert starters.min() >= 8 and starters.max() <= 12   # a near-fixed number, not 7 to 16


def test_bonus_follows_fpl_tie_rules():
    inf = -np.inf
    score = np.array([[30, 30, 30, 30], [25, 30, 20, 20], [20, 10, 20, 15], [5, 5, 15, 15], [inf, 40, inf, inf]], float)
    assert engine.award_bonus(score).tolist() == [[3, 2, 3, 3], [2, 2, 2, 2], [1, 0, 2, 1], [0, 0, 0, 1], [0, 3, 0, 0]]


def test_a_match_is_internally_consistent():
    match = pd.concat([_club(1, team_rate=1.6, against_rate=1.1), _club(2, team_rate=1.1, against_rate=1.6)],
                      ignore_index=True)
    result = engine.simulate_match(match, SIMS, np.random.default_rng(3), RULES_2025)
    state, clean, goals = result["minutes"], result["clean"], result["goals"]
    # A clean sheet needs 60+ minutes; nobody scores without playing.
    assert not (clean & (state < 2)).any()
    assert not ((goals > 0) & (state == 0)).any()
    # Bonus: at most 3 + 2 + 1 plus ties, and only for players who played.
    bonus = result["bonus"]
    assert not ((bonus > 0) & (state == 0)).any()
    assert 6 <= bonus.sum(axis=0).mean() < 7
    # A sure 90-minute keeper keeps a clean sheet with the Poisson chance.
    keeper = 0
    sure = state[keeper] == 2
    assert clean[keeper][sure].mean() == pytest.approx(np.exp(-1.1), abs=0.02)
    # A club's players never score more than its goals: shares add to < 1 here.
    first = (match["club"] == 1).to_numpy()
    weights = match.loc[first, "goal_w"].to_numpy()
    played = (state[first] == 2) * 90 + (state[first] == 1) * 20
    expected = 1.6 * (weights[:, None] * played / 90).sum(axis=0).mean()
    assert goals[first].sum(axis=0).mean() == pytest.approx(expected, rel=0.05)


def test_doubles_add_up_and_summaries():
    points = np.array([[2, 2, 10, 0], [1, 3, 2, 2], [5, 5, 5, 5]], dtype=np.int16)
    totals, labels = report.per_row(points, np.array([7, 7, 9]))
    assert labels.tolist() == [7, 9]
    assert totals[0].tolist() == [3, 5, 12, 2]
    table = report.summary(totals)
    assert table.loc[0, "haul"] == pytest.approx(0.25)
    assert table.loc[1, "blank"] == 0


def test_captaincy_odds_add_to_one():
    rng = np.random.default_rng(4)
    points = np.vstack([rng.poisson(6, 5000), rng.poisson(2, 5000), rng.poisson(2, 5000)])
    odds = report.captaincy(points, rng)
    assert odds.sum() == pytest.approx(1.0)
    assert odds[0] > 0.8


def test_an_injured_player_does_not_play():
    params = pd.DataFrame({"p_none": [0.1, 0.1], "p_short": [0.2, 0.2], "p_full": [0.7, 0.7]})
    adjusted = report.apply_availability(params, np.array([0.0, 0.75]))
    assert adjusted.loc[0, "p_none"] == pytest.approx(1.0)
    assert adjusted.loc[1, "p_full"] == pytest.approx(0.525)
    assert adjusted[["p_none", "p_short", "p_full"]].sum(axis=1).tolist() == pytest.approx([1.0, 1.0])


def test_pit_is_uniform_for_a_matching_distribution():
    rng = np.random.default_rng(5)
    draws = rng.poisson(3, (4000, 1000))
    actual = rng.poisson(3, 4000)
    values = report.pit(draws, actual, rng)
    assert np.histogram(values, bins=5, range=(0, 1))[0] / 4000 == pytest.approx([0.2] * 5, abs=0.03)


def test_outlook_rows_for_the_website():
    table = report.summary(np.array([[0, 2, 12, 6], [1, 1, 1, 1]]))
    table["player_code"] = [101, 202]
    table["availability"] = [0.75, np.nan]
    table["fixture"] = ["LEE (H)", ""]
    rows = report.outlook_rows({"season": "2026-27", "target": 15, "trained_through": 14, "table": table})
    assert [row[:5] for row in rows] == [("2026-27", 15, 101, report.MODEL_NAME, 14),
                                         ("2026-27", 15, 202, report.MODEL_NAME, 14)]
    assert rows[0][5] == pytest.approx(5.0)        # mean
    assert rows[0][9:11] == (0.5, 0.25)            # blank, haul
    assert rows[0][11:] == (0.75, "LEE (H)")
    assert rows[1][11:] == (None, None)            # unknown availability and no fixture stay empty
    assert len(rows[0]) == 13
