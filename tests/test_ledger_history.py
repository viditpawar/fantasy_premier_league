"""Ledger history (audit R10): every forecast change before a deadline is kept; unchanged runs add nothing."""

import os
from importlib import resources

import psycopg
import pytest
from psycopg.conninfo import conninfo_to_dict

from fpl_nexus.evaluate import forecast_runs, ledger

URL = os.environ.get("FPL_TEST_DATABASE_URL")
needs_db = pytest.mark.skipif(not URL, reason="Isolated Postgres test URL not provided")
SEASON = "2099-00"


@pytest.fixture
def conn():
    if not conninfo_to_dict(URL).get("dbname", "").endswith("_test"):
        pytest.fail("Database tests require a dedicated database whose name ends in _test.")
    schema = resources.files("fpl_nexus.db").joinpath("schema.sql").read_text()
    with psycopg.connect(URL, connect_timeout=15) as connection:
        connection.execute(
            "DO $$ BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'anon') THEN CREATE ROLE anon NOLOGIN; END IF; END $$;")
        connection.execute(schema)
        connection.execute("insert into gameweeks (season, id, name, deadline_time) values "
                           "(%s, 1, 'GW1', now() - interval '7 days'), (%s, 2, 'GW2', now() + interval '2 days')",
                           (SEASON, SEASON))
        yield connection
        connection.rollback()


def history(conn, source="learned"):
    return conn.execute("select player_code, predicted_points from ledger_history where season = %s and source = %s "
                        "order by generated_at, player_code", (SEASON, source)).fetchall()


@needs_db
def test_only_changed_forecasts_for_the_deadline_week_are_appended(conn):
    points = {10: {2: 5.0, 3: 4.0}, 11: {2: 3.0, 3: 3.5}}
    assert ledger.record(conn, SEASON, "learned", points, model_version="v1")["deadline_gw"] == 2
    assert len(history(conn)) == 2                                         # GW3 rows are not kept in history
    ledger.record(conn, SEASON, "learned", points, model_version="v1")
    assert len(history(conn)) == 2                                         # nothing changed, nothing added
    points[10][2] = 5.6
    ledger.record(conn, SEASON, "learned", points, model_version="v2")
    assert [(c, float(p)) for c, p in history(conn)] == [(10, 5.0), (11, 3.0), (10, 5.6), (11, 3.0)]
    latest = dict(conn.execute("select player_code, predicted_points from ledger_predictions "
                               "where season = %s and gameweek = 2", (SEASON,)).fetchall())
    assert float(latest[10]) == 5.6                                        # the scored copy is still the last one


@needs_db
def test_archive_keeps_all_weeks_and_model_revisions_with_shared_payloads(conn):
    forecast = {10: {2: 5.0, 3: 4.0}, 11: {2: 3.0, 3: 3.5}}
    ledger.record(conn, SEASON, "learned", forecast, model_version="v1")
    ledger.record(conn, SEASON, "learned", forecast, model_version="v2")
    rows = conn.execute(
        "select model_version, target_gameweeks, output_digest from forecast_runs order by recorded_at").fetchall()
    assert [r[:2] for r in rows] == [("v1", [2, 3]), ("v2", [2, 3])]
    assert rows[0][2] == rows[1][2]
    assert [10, 3, 4.0, None, None] in forecast_runs.read_payload(conn, rows[1][2])
    with pytest.raises(psycopg.errors.RaiseException):
        conn.execute("update forecast_runs set model_version = 'v3'")


@needs_db
def test_history_is_append_only_and_kept_per_source(conn):
    ledger.record(conn, SEASON, "learned", {10: {2: 5.0}})
    ledger.record(conn, SEASON, "nexus", {10: {2: 5.0}})
    assert len(history(conn, "nexus")) == 1
    with pytest.raises(psycopg.errors.RaiseException):
        conn.execute("delete from ledger_history where season = %s", (SEASON,))


@needs_db
def test_nothing_is_written_after_the_deadline(conn):
    conn.execute("update gameweeks set deadline_time = now() - interval '1 hour' where season = %s and id = 2",
                 (SEASON,))
    assert ledger.record(conn, SEASON, "learned", {10: {2: 5.0}})["recorded"] == 0
    assert history(conn) == []
