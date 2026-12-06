"""Bookmaker odds: parsing, deadline safety, implied rates and the match-model blend."""

from datetime import UTC, date, datetime, timedelta

import numpy as np
import pytest

from fpl_nexus.ingest import odds
from fpl_nexus.models import match

HEADER = "Div,Date,Time,HomeTeam,AwayTeam,FTHG,FTAG,AvgH,AvgD,AvgA,Avg>2.5,Avg<2.5,AvgCH\n"


def test_parse_removes_the_margin_and_keeps_only_premier_league_rows():
    text = ("﻿" + HEADER
            + "E0,12/12/2026,15:00,Arsenal,Man United,,,1.50,4.20,6.50,1.70,2.20,1.40\n"
            + "E1,12/12/2026,15:00,Hull,Leeds,,,2.0,3.4,3.6,1.9,1.9,2.0\n"
            + "E0,13/12/2026,16:30,Tottenham,Liverpool,,,3.10,3.70,,1.60,2.40,3.00\n")
    rows, incomplete = odds.parse(text)
    assert len(rows) == 1 and incomplete == 1
    row = rows[0]
    assert (row["home_code"], row["away_code"]) == (3, 1)
    assert row["p_home"] + row["p_draw"] + row["p_away"] == pytest.approx(1.0)
    assert row["p_home"] > row["p_away"]
    assert row["p_over"] == pytest.approx((1 / 1.70) / (1 / 1.70 + 1 / 2.20))
    # Closing odds (AvgCH) are never read.
    assert row["p_home"] == pytest.approx((1 / 1.5) / (1 / 1.5 + 1 / 4.2 + 1 / 6.5))


def test_parse_refuses_an_unknown_club():
    text = HEADER + "E0,12/12/2026,15:00,Arsenal,Atlantis FC,,,1.5,4.2,6.5,1.7,2.2,\n"
    with pytest.raises(ValueError, match="Atlantis"):
        odds.parse(text)


def test_collection_is_friday_for_weekends_and_tuesday_midweek():
    friday = date(2026, 12, 11)
    for day in range(4):                      # Friday to Monday
        stamp = odds.collected_at(friday + timedelta(days=day))
        assert stamp == datetime(2026, 12, 11, odds.COLLECTION_HOUR_UTC, tzinfo=UTC)
    tuesday = date(2026, 12, 15)
    for day in range(3):                      # Tuesday to Thursday
        stamp = odds.collected_at(tuesday + timedelta(days=day))
        assert stamp == datetime(2026, 12, 15, odds.COLLECTION_HOUR_UTC, tzinfo=UTC)


def test_season_code():
    assert odds.season_code("2025-26") == "2526"


def test_implied_rates_recover_the_rates_behind_the_probabilities():
    home, away = np.array([2.1, 0.8, 1.3]), np.array([0.7, 1.9, 1.3])
    p = match.probabilities(home, away)
    over = 1 - match.poisson.cdf(2, home + away)
    got_home, got_away = match.implied_rates(p["home"], p["away"], over)
    assert np.allclose(got_home, home, atol=1e-3)
    assert np.allclose(got_away, away, atol=1e-3)
    missing = match.implied_rates([0.5], [np.nan], [0.5])
    assert np.isnan(missing[0]).all()


START = datetime(2024, 8, 10, 14, tzinfo=UTC)


def _fixtures():
    rows, fixture = [], 0
    for gameweek in (1, 2):
        kickoff = START + timedelta(days=7 * (gameweek - 1))
        for home, away in ((1, 2), (3, 4)):
            fixture += 1
            rows.append(("2024-25", fixture, gameweek, kickoff, home, away, f"C{home}", f"C{away}", 1, 1, True))
    return rows


def test_odds_count_only_if_collected_by_the_deadline():
    deadline = START - timedelta(minutes=90)
    odds_rows = [("2024-25", 1, deadline - timedelta(hours=20), 2.0, 0.8),   # before: usable
                 ("2024-25", 2, deadline + timedelta(days=3), 1.5, 1.0)]     # after: not usable
    data = match.build_matches(_fixtures(), [], [], odds_rows)
    position = {int(f): i for i, f in enumerate(data.fixture)}
    assert data.odds_usable[position[1]]
    assert not data.odds_usable[position[2]]
    assert not data.odds_usable[position[3]] and np.isnan(data.odds_home[position[3]])


class _Flat:
    """A stand-in fitted model: every side expects one goal."""

    def predict(self, X):
        return np.ones(len(X))


def test_the_blend_is_geometric_and_ignores_unusable_odds():
    deadline = START - timedelta(minutes=90)
    odds_rows = [("2024-25", 1, deadline - timedelta(hours=20), 4.0, 0.25),
                 ("2024-25", 2, deadline + timedelta(days=3), 4.0, 0.25)]
    data = match.build_matches(_fixtures(), [], [], odds_rows)
    index = np.array([list(data.fixture).index(1), list(data.fixture).index(2)])
    plain = match.expected_goals(_Flat(), data, index)
    assert np.allclose(plain, 1.0)
    home, away = match.expected_goals(_Flat(), data, index, odds_weight=0.5)
    assert home[0] == pytest.approx(2.0) and away[0] == pytest.approx(0.5)   # sqrt(1 * 4), sqrt(1 * 0.25)
    assert home[1] == pytest.approx(1.0) and away[1] == pytest.approx(1.0)   # collected after the deadline
    full = match.expected_goals(_Flat(), data, index, odds_weight=1.0)
    assert full[0][0] == pytest.approx(4.0)
