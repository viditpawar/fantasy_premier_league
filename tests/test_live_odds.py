"""The Odds API collector: per-market medians, read-time limits, its own source, and when it spends credits."""

import os
from datetime import UTC, datetime, timedelta
from importlib import resources

import psycopg
import pytest
from psycopg.conninfo import conninfo_to_dict

from fpl_nexus.ingest import live_odds, odds

URL = os.environ.get("FPL_TEST_DATABASE_URL")
needs_db = pytest.mark.skipif(not URL, reason="Isolated Postgres test URL not provided")
NOW = datetime(2099, 1, 9, 12, 0, tzinfo=UTC)
DEADLINE = datetime(2099, 1, 9, 18, 30, tzinfo=UTC)


def book(key, updated, result=None, goals=None, point=2.5):
    markets = []
    if result:
        markets.append({"key": "h2h", "last_update": updated.isoformat(), "outcomes": [
            {"name": "Liverpool", "price": result[0]}, {"name": "Draw", "price": result[1]},
            {"name": "Manchester City", "price": result[2]}]})
    if goals:
        markets.append({"key": "totals", "last_update": updated.isoformat(), "outcomes": [
            {"name": "Over", "price": goals[0], "point": point}, {"name": "Under", "price": goals[1], "point": point}]})
    return {"key": key, "markets": markets}


def event(*books, home="Liverpool", kickoff=DEADLINE + timedelta(hours=20)):
    return {"home_team": home, "away_team": "Manchester City", "commence_time": kickoff.isoformat(),
            "bookmakers": list(books)}


def test_each_market_is_the_median_of_the_books_quoting_it():
    earlier = NOW - timedelta(minutes=30)
    rows, issues = live_odds.parse([event(
        book("a", earlier, (2.4, 3.5, 2.9)),                         # 1X2 only
        book("b", earlier, (2.5, 3.4, 2.8), (1.8, 2.0)),
        book("c", earlier, (2.6, 3.3, 2.7), (1.9, 1.9)),
        book("d", earlier, None, (1.7, 2.1), point=3.5),             # another line: ignored
    )], NOW)
    assert not issues and len(rows) == 1
    row = rows[0]
    assert row["odds"] == (2.5, 3.4, 2.8, 1.85, 1.95) and row["books"] == (3, 2)
    assert (row["home_code"], row["away_code"]) == (14, 43) and row["published_at"] == earlier
    assert row["p_home"] + row["p_draw"] + row["p_away"] == pytest.approx(1)
    assert odds.market_issue(row) is None


def test_quotes_updated_after_the_read_unknown_clubs_and_started_matches_are_left_out():
    later = NOW + timedelta(minutes=1)
    rows, issues = live_odds.parse([
        event(book("a", later, (2.5, 3.4, 2.8), (1.8, 2.0))),
        event(book("a", NOW, (2.5, 3.4, 2.8), (1.8, 2.0)), home="Unknown FC"),
        event(book("a", NOW, (2.5, 3.4, 2.8), (1.8, 2.0)), kickoff=NOW),
        event(book("a", NOW, (2.5, 3.4, 2.8))),
    ], NOW)
    assert rows == [] and issues == {"missing_market": 2, "unknown_club": 1, "started_or_missing_kickoff": 1}


def test_promoted_club_names_are_known():
    for name, code in {"Hull City": 88, "Ipswich Town": 40, "Sunderland": 56, "Coventry City": 9}.items():
        assert live_odds.CLUBS[name] == code


class FakeConn:
    def __init__(self, last):
        self.last = last

    def execute(self, sql, params):
        assert "source = %s" in sql and params[1] == live_odds.SOURCE
        return type("R", (), {"fetchone": lambda _: (self.last,)})()


def test_credits_are_spent_only_near_a_deadline_and_not_too_often(monkeypatch):
    monkeypatch.setattr(live_odds, "open_deadline", lambda conn, season: (20, DEADLINE))
    assert "not within 30 hours" in live_odds.due(FakeConn(None), "2099-00", DEADLINE - timedelta(hours=31), 6)
    assert live_odds.due(FakeConn(None), "2099-00", DEADLINE - timedelta(hours=29), 6) is None
    assert "read 2.0 hours ago" in live_odds.due(FakeConn(NOW - timedelta(hours=2)), "2099-00", NOW, 6)
    assert live_odds.due(FakeConn(NOW - timedelta(hours=2)), "2099-00", NOW, 1.5) is None
    monkeypatch.setattr(live_odds, "open_deadline", lambda conn, season: None)
    assert live_odds.due(FakeConn(None), "2099-00", NOW, 6) == "no open gameweek"


@pytest.fixture
def conn():
    if not conninfo_to_dict(URL).get("dbname", "").endswith("_test"):
        pytest.fail("Database tests require a dedicated database whose name ends in _test.")
    schema = resources.files("fpl_nexus.db").joinpath("schema.sql").read_text()
    with psycopg.connect(URL, connect_timeout=15) as connection:
        connection.execute(
            "DO $$ BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'anon') THEN CREATE ROLE anon NOLOGIN; END IF; END $$;")
        connection.execute(schema)
        connection.execute("insert into teams (season, id, code, name, short_name) values "
                           "('2099-00', 1, 14, 'Liverpool', 'LIV'), ('2099-00', 2, 43, 'Man City', 'MCI')")
        connection.execute("insert into gameweeks (season, id, name, deadline_time) values ('2099-00', 20, 'GW20', %s)",
                           (DEADLINE,))
        connection.execute("insert into fixtures (season, id, gameweek, team_h, team_a, kickoff_time) "
                           "values ('2099-00', 7, 20, 1, 2, %s)", (DEADLINE + timedelta(hours=20),))
        yield connection
        connection.rollback()


@needs_db
def test_observations_are_stored_under_their_own_source_and_the_champion_odds_ignore_them(conn):
    rows, _ = live_odds.parse([event(book("b", NOW, (2.5, 3.4, 2.8), (1.8, 2.0)))], NOW)
    result = odds.store(conn, "2099-00", rows, live_odds.URL, "sha", NOW, source=live_odds.SOURCE,
                        target_gameweek=20)
    assert result["observed"] == 1
    stored = conn.execute("select source, time_basis, file_url, fixture_gameweek from odds_snapshots "
                          "where season = '2099-00'").fetchall()
    assert stored == [(live_odds.SOURCE, "observed", live_odds.URL, 20)]      # no key in the stored URL
    assert odds.strict_odds(conn, "2099-00", DEADLINE) == {}
    assert live_odds.due(conn, "2099-00", NOW + timedelta(hours=1), 6) == "GW20 was read 1.0 hours ago"
