"""Odds snapshots (audit V2): history is kept, timing is labelled, and quality problems are caught."""

import os
from datetime import UTC, date, datetime, time, timedelta
from importlib import resources

import numpy as np
import psycopg
import pytest
from psycopg.conninfo import conninfo_to_dict

from fpl_nexus.ingest import odds
from fpl_nexus.models import match

DEADLINE = datetime(2099, 1, 9, 18, 30, tzinfo=UTC)


def parsed(home=14, away=43, day=date(2099, 1, 10), prices=(2.5, 3.4, 2.8, 1.8, 2.0)):
    result = 1 / np.array(prices[:3])
    goals = 1 / np.array(prices[3:])
    margins = (float(result.sum()), float(goals.sum()))
    result, goals = result / result.sum(), goals / goals.sum()
    return {"home_code": home, "away_code": away, "match_date": day, "collected_at": odds.collected_at(day),
            "source_kickoff": datetime.combine(day, time(14, 30), tzinfo=odds.UK),
            "p_home": float(result[0]), "p_draw": float(result[1]), "p_away": float(result[2]),
            "p_over": float(goals[0]), "odds": tuple(prices), "margins": margins}


def test_time_basis_is_observed_only_when_downloaded_before_the_deadline():
    assert odds.time_basis(DEADLINE - timedelta(seconds=1), DEADLINE) == "observed"
    assert odds.time_basis(DEADLINE, DEADLINE) == "inferred"
    assert odds.time_basis(DEADLINE + timedelta(days=30), DEADLINE) == "inferred"
    assert odds.time_basis(DEADLINE - timedelta(days=1), None) == "inferred"


def test_snapshot_rows_keep_live_observations_and_skip_identical_archive_rows():
    row = parsed()
    kickoff = datetime(2099, 1, 10, 14, 30, tzinfo=UTC)
    fixtures = {(14, 43): (7, kickoff, DEADLINE, 20)}
    rates = (np.array([1.4]), np.array([1.2]))
    first = odds.snapshot_rows("2099-00", [(7, row)], rates, fixtures, {}, DEADLINE - timedelta(days=1), "u", "h1")
    assert len(first) == 1
    assert first[0][7] == "observed" and first[0][12:17] == (2.5, 3.4, 2.8, 1.8, 2.0)
    previous = {7: (row["odds"], row["match_date"], 20, kickoff, DEADLINE)}
    unchanged = odds.snapshot_rows("2099-00", [(7, row)], rates, fixtures, previous,
                                   DEADLINE + timedelta(days=5), "u", "h2")
    assert unchanged == []
    revised = odds.snapshot_rows("2099-00", [(7, parsed(prices=(2.4, 3.4, 2.9, 1.8, 2.0)))], rates, fixtures,
                                 previous, DEADLINE + timedelta(days=5), "u", "h3")
    assert len(revised) == 1 and revised[0][7] == "inferred"


def test_quality_flags_duplicates_margins_dates_and_rates():
    good, dupe = parsed(), parsed()
    bad_margin = parsed(home=1, away=2, prices=(1.2, 1.3, 1.4, 1.8, 2.0))       # inverse sum far above 1.25
    moved = parsed(home=3, away=4, day=date(2099, 2, 20))
    rows = [good, dupe, bad_margin, moved, parsed(home=5, away=6)]
    fixtures = {(14, 43): (7, datetime(2099, 1, 10, 14, 30, tzinfo=UTC), DEADLINE),
                (1, 2): (8, datetime(2099, 1, 10, 15, tzinfo=UTC), DEADLINE),
                (3, 4): (9, datetime(2099, 1, 11, 15, tzinfo=UTC), DEADLINE)}
    matched = [(7, good), (8, bad_margin), (9, moved)]
    rates = (np.array([1.4, 9.0, 0.9]), np.array([1.2, 0.5, 1.6]))
    issues = odds.quality(rows, matched, fixtures, rates)
    assert issues["duplicate_fixture"]["count"] == 1
    assert issues["unmatched_fixture"]["count"] == 1                 # 5 v 6 is not an FPL fixture
    assert issues["margin_out_of_range"]["count"] == 1
    assert issues["date_differs_from_fpl"]["count"] == 1
    assert issues["extreme_goal_rate"]["count"] == 1                 # 9.0 goals
    clean = odds.quality([good], [(7, good)], fixtures, (np.array([1.4]), np.array([1.2])))
    assert clean == {}


def test_quality_flags_rates_that_contradict_the_win_chances():
    favourite = parsed(prices=(1.5, 4.5, 6.5, 1.8, 2.0))                   # home strong favourite
    fixtures = {(14, 43): (7, datetime(2099, 1, 10, 15, tzinfo=UTC), DEADLINE)}
    issues = odds.quality([favourite], [(7, favourite)], fixtures, (np.array([0.8]), np.array([1.9])))
    assert issues["inconsistent_markets"]["count"] == 1


# --- database ------------------------------------------------------------------------------------------

URL = os.environ.get("FPL_TEST_DATABASE_URL")
needs_db = pytest.mark.skipif(not URL, reason="Isolated Postgres test URL not provided")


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
def test_store_keeps_every_distinct_observation_and_strict_odds_reads_only_pre_deadline(conn):
    first = odds.store(conn, "2099-00", [parsed()], "u", "h1", DEADLINE - timedelta(days=1))
    assert first["snapshots"] == 1 and first["observed"] == 1
    again = odds.store(conn, "2099-00", [parsed()], "u", "h1", DEADLINE - timedelta(hours=1))
    assert again["snapshots"] == 1
    revised = odds.store(conn, "2099-00", [parsed(prices=(2.2, 3.5, 3.2, 1.7, 2.1))], "u", "h2",
                         DEADLINE + timedelta(days=3))
    assert revised["snapshots"] == 1 and revised["observed"] == 0
    kept = conn.execute("select time_basis, odds_home from odds_snapshots where season = '2099-00' "
                        "order by retrieved_at").fetchall()
    assert [(b, float(h)) for b, h in kept] == [("observed", 2.5), ("observed", 2.5), ("inferred", 2.2)]
    strict = odds.strict_odds(conn, "2099-00", DEADLINE - timedelta(hours=2))
    assert strict[7]["retrieved_at"] == DEADLINE - timedelta(days=1)
    assert odds.strict_odds(conn, "2099-00", DEADLINE)[7]["retrieved_at"] == DEADLINE - timedelta(hours=1)
    latest = conn.execute("select p_home from fixture_odds where season = '2099-00' and fixture_id = 7").fetchone()
    assert float(latest[0]) == pytest.approx(round(parsed(prices=(2.2, 3.5, 3.2, 1.7, 2.1))["p_home"], 5))


@needs_db
def test_strict_odds_is_empty_when_everything_was_downloaded_after_the_deadline(conn):
    odds.store(conn, "2099-00", [parsed()], "u", "h1", DEADLINE + timedelta(days=1))
    assert odds.strict_odds(conn, "2099-00", DEADLINE + timedelta(days=2)) == {}
    assert not match.load_matches(conn).odds_usable.any()


@needs_db
def test_model_records_only_the_exact_snapshot_available_at_its_cutoff(conn):
    earlier, later = DEADLINE - timedelta(hours=2), DEADLINE - timedelta(minutes=30)
    odds.store(conn, "2099-00", [parsed()], "u", "h1", earlier)
    odds.store(conn, "2099-00", [parsed(prices=(2.2, 3.5, 3.2, 1.7, 2.1))], "u", "h2", later)
    data = match.load_matches(conn, cutoff=earlier + timedelta(minutes=1))
    snapshot_id = conn.execute("select snapshot_id from odds_snapshots where retrieved_at = %s", (earlier,)).fetchone()[0]
    assert match.fixture_inputs(data, [0], 0.75, match._days(later))[0]["odds_snapshot_id"] == snapshot_id
    assert match.fixture_inputs(data, [0], 0.75, match._days(earlier))[0]["odds_snapshot_id"] is None
    fixture = match.fixture_inputs(data, [0], 0.75, match._days(later))[0]
    forecast = {"gameweek": 20, "fixture_id": 7, "home_goals": 1.4, "away_goals": 1.3,
                "p_home": 0.38, "p_draw": 0.28, "p_away": 0.34, "home_clean_sheet": 0.27,
                "away_clean_sheet": 0.25, "odds_snapshot_id": snapshot_id, "fixture_inputs": fixture}
    assert match.record_forecasts(conn, "2099-00", [forecast])["recorded"] == 1
    assert conn.execute("select odds_snapshot_id from match_forecasts").fetchone() == (snapshot_id,)
    assert conn.execute("select odds_snapshot_ids from forecast_runs where source = 'match'").fetchone() == ([snapshot_id],)


@needs_db
def test_rescheduled_fixture_requires_a_fresh_observation_even_if_prices_are_unchanged(conn):
    old_cutoff = DEADLINE - timedelta(hours=1)
    odds.store(conn, "2099-00", [parsed()], "u", "h1", old_cutoff)
    later_deadline = DEADLINE + timedelta(hours=1)
    conn.execute("update gameweeks set deadline_time = %s where season = '2099-00'", (later_deadline,))
    assert odds.strict_odds(conn, "2099-00", later_deadline) == {}
    fresh = odds.store(conn, "2099-00", [parsed()], "u", "h1", DEADLINE)
    assert fresh["observed"] == 1
    new = odds.strict_odds(conn, "2099-00", later_deadline)[7]
    assert new["deadline"] == later_deadline
    assert new["retrieved_at"] == DEADLINE


@needs_db
def test_duplicate_bad_market_and_fixture_date_are_rejected_before_either_table_is_written(conn):
    for rows in ([parsed(), parsed()], [parsed(day=date(2099, 1, 11))],
                 [parsed() | {"source_kickoff": DEADLINE + timedelta(hours=21)}],
                 [parsed() | {"p_home": float("nan")}]):
        result = odds.store(conn, "2099-00", rows, "u", "h1", DEADLINE - timedelta(hours=1))
        assert result["stored"] == 0
        assert result["rejected"] == len(rows)
    assert conn.execute("select count(*) from odds_snapshots").fetchone() == (0,)
    assert conn.execute("select count(*) from fixture_odds").fetchone() == (0,)
    conn.execute("insert into fixtures (season, id, gameweek, team_h, team_a, kickoff_time) "
                 "values ('2099-00', 8, 20, 1, 2, %s)", (DEADLINE + timedelta(hours=20),))
    ambiguous = odds.store(conn, "2099-00", [parsed()], "u", "h1", DEADLINE - timedelta(hours=1))
    assert ambiguous["stored"] == 0 and ambiguous["unmatched"] == 1


@needs_db
def test_odds_snapshots_are_append_only(conn):
    odds.store(conn, "2099-00", [parsed()], "u", "h1", DEADLINE - timedelta(days=1))
    for statement in ("update odds_snapshots set odds_home = 9", "delete from odds_snapshots"):
        conn.execute("savepoint s")
        with pytest.raises(psycopg.errors.RaiseException):
            conn.execute(statement)
        conn.execute("rollback to savepoint s")
