"""The match model: sound probabilities, no look-ahead, sensible ratings."""

from datetime import UTC, datetime, timedelta

import numpy as np
import pytest

from fpl_nexus.models import match

pytest.importorskip("sklearn")

START = datetime(2024, 8, 10, 14, tzinfo=UTC)


def league(seasons=("2023-24", "2024-25"), strong=1, goals=None, promoted_in=None):
    """Double round robin of four clubs per season, one gameweek a week.

    Club `strong` scores three a game, everyone else one. `promoted_in` maps a
    season to (club leaving, club arriving).
    """
    goals = goals or {}
    rows, fixture = [], 0
    clubs = [1, 2, 3, 4]
    for number, season in enumerate(seasons):
        if promoted_in and season in promoted_in:
            leaving, arriving = promoted_in[season]
            clubs = [arriving if c == leaving else c for c in clubs]
        pairs = [(h, a) for h in clubs for a in clubs if h != a]
        for gameweek in range(1, len(pairs) // 2 + 1):
            kickoff = START + timedelta(days=365 * number + 7 * (gameweek - 1))
            for home, away in pairs[(gameweek - 1) * 2: gameweek * 2]:
                fixture += 1
                home_goals = goals.get((season, fixture, "h"), 3 if home == strong else 1)
                away_goals = goals.get((season, fixture, "a"), 3 if away == strong else 1)
                rows.append((season, fixture, gameweek, kickoff, home, away, f"C{home}", f"C{away}",
                             home_goals, away_goals, True))
    return rows


def test_probabilities_are_a_distribution():
    p = match.probabilities(np.array([1.4, 2.5]), np.array([1.4, 0.6]))
    total = p["home"] + p["draw"] + p["away"]
    assert np.allclose(total, 1.0)
    assert p["home"][0] == pytest.approx(p["away"][0])
    assert p["home"][1] > 0.6
    # A clean sheet is the opponent scoring none.
    assert p["home_clean_sheet"][1] == pytest.approx(np.exp(-0.6), abs=1e-6)


def test_build_marks_promoted_clubs_and_reconstructs_deadlines():
    data = match.build_matches(
        league(promoted_in={"2024-25": (4, 9)}), [], [("2024-25", 2, START + timedelta(days=372))]
    )
    arriving = data.codes.index(9)
    in_new_season = data.season == "2024-25"
    assert data.home_promoted[in_new_season & (data.home == arriving)].all()
    assert not data.home_promoted[data.season == "2023-24"].any()
    first_kickoff = data.kickoff[(data.season == "2023-24") & (data.gameweek == 1)].min()
    assert data.deadlines[("2023-24", 1)] == pytest.approx(first_kickoff - 1.5 / 24)
    assert data.deadlines[("2024-25", 2)] == pytest.approx(match._days(START + timedelta(days=372)))


def test_expected_goals_blend_and_fall_back_to_goals():
    target = match._target(np.array([2.0, 1.0]), np.array([1.0, np.nan]), 0.75)
    assert target.tolist() == [1.25, 1.0]


def test_live_gameweek_uses_only_recorded_deadlines_in_chronological_order():
    data = match.build_matches(league(("2024-25",)), [],
                               [("2024-25", 2, START + timedelta(days=8)),
                                ("2024-25", 3, START + timedelta(days=7))])
    assert match.open_gameweek(data, "2024-25", match._days(START - timedelta(days=1))) == 3
    assert match.open_gameweek(data, "2024-25", match._days(START + timedelta(days=9))) is None


def test_a_strong_attack_is_learned():
    data = match.build_matches(league(), [], [])
    run = match.walk_forward(data, "2024-25", {"half_life": 240, "xg_weight": 0.0, "alpha": 0.003})
    strong = data.codes.index(1)
    index = run["index"]
    home_strong = data.home[index] == strong
    assert run["model"][home_strong, 0].mean() > 2.0
    assert run["model"][~home_strong & (data.away[index] != strong), 0].mean() < 1.6


def test_forecasts_never_see_their_own_or_later_results():
    config = {"half_life": 240, "xg_weight": 0.0, "alpha": 0.003}
    plain = match.build_matches(league(), [], [])
    # Change every result from gameweek 3 of the tested season onwards.
    late = {
        (r[0], r[1], side): 9
        for r in league() if r[0] == "2024-25" and r[2] >= 3
        for side in ("h", "a")
    }
    changed = match.build_matches(league(goals=late), [], [])
    first = match.walk_forward(plain, "2024-25", config)
    second = match.walk_forward(changed, "2024-25", config)
    early = first["gameweek"] <= 3
    assert np.allclose(first["model"][early], second["model"][early])
    assert not np.allclose(first["model"][~early], second["model"][~early])


def test_gate_needs_holdout_gains_and_no_current_regression():
    better = {"difference": -0.01}
    holdout = {"goals_log_loss": better, "result_log_loss": better, "clean_sheet_brier": better}
    assert match.gate(holdout, {"goals_log_loss": better})["passed"]
    assert not match.gate(holdout, {"goals_log_loss": {"difference": 0.02}})["passed"]
    assert not match.gate({**holdout, "result_log_loss": {"difference": 0.0}}, {"goals_log_loss": better})["passed"]


def test_forecast_covers_only_unplayed_fixtures():
    rows = league()
    rows = [(*r[:8], None, None, False) if r[0] == "2024-25" and r[2] >= 5 else r for r in rows]
    data = match.build_matches(rows, [], [])
    now = data.deadlines[("2024-25", 5)] - 0.5
    upcoming = match.forecast(data, "2024-25", 5, 6, now)
    assert {r["gameweek"] for r in upcoming} == {5, 6}
    assert all(0 < r["p_home"] < 1 and r["home_goals"] > 0 for r in upcoming)


def test_recording_respects_the_deadline():
    from unittest.mock import MagicMock

    row = {"gameweek": 15, "fixture_id": 1, "home_goals": 1.5, "away_goals": 1.1, "p_home": 0.45,
           "p_draw": 0.27, "p_away": 0.28, "home_clean_sheet": 0.33, "away_clean_sheet": 0.22}
    closed = MagicMock()
    closed.execute.return_value.fetchone.return_value = (15, datetime.now(UTC) - timedelta(minutes=5))
    assert match.record_forecasts(closed, "2026-27", [row])["recorded"] == 0
    closed.cursor.return_value.executemany.assert_not_called()

    open_ = MagicMock()
    open_.execute.return_value.fetchone.return_value = (15, datetime.now(UTC) + timedelta(days=2))
    stale = {**row, "gameweek": 14, "fixture_id": 2}
    saved = match.record_forecasts(open_, "2026-27", [row, stale])
    assert saved["recorded"] == 1 and saved["deadline_gw"] == 15 and saved["forecast_run_id"]
