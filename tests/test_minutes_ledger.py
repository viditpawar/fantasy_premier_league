"""Start-chance ledger (audit V1): history is kept and evaluation reads only pre-deadline forecasts."""

import os
from datetime import UTC, datetime, timedelta
from importlib import resources

import pandas as pd
import psycopg
import pytest
from psycopg.conninfo import conninfo_to_dict

from fpl_nexus.models import starts

T0 = datetime(2026, 12, 12, 13, 30, tzinfo=UTC)


def row(code, generated, recorded=None, p=0.5):
    return {"player_code": code, "generated_at": generated, "recorded_at": recorded or generated, "p_start": p}


def test_latest_before_takes_the_last_forecast_strictly_before_the_deadline():
    rows = [row(1, T0 - timedelta(days=2), p=0.4), row(1, T0 - timedelta(hours=1), p=0.7),
            row(1, T0 + timedelta(minutes=5), p=0.99),                       # after the deadline
            row(2, T0 - timedelta(hours=3), recorded=T0 + timedelta(seconds=1), p=0.8),  # recorded late
            row(3, T0, p=0.6)]                                                # exactly at the deadline
    chosen = starts.latest_before(rows, T0)
    assert set(chosen) == {1}
    assert chosen[1]["p_start"] == 0.7


def test_latest_before_does_not_depend_on_row_order():
    rows = [row(1, T0 - timedelta(hours=h), p=h / 10) for h in (5, 1, 3)]
    assert starts.latest_before(rows, T0)[1]["p_start"] == 0.1
    assert starts.latest_before(list(reversed(rows)), T0)[1]["p_start"] == 0.1


def test_artifact_changes_with_the_training_data():
    a = pd.DataFrame({"kickoff": [1.0, 2.0]})
    b = pd.DataFrame({"kickoff": [1.0, 2.0, 3.0]})
    assert starts.artifact("s", a) == starts.artifact("s", a)
    assert starts.artifact("s", a) != starts.artifact("s", b)
    assert starts.artifact("s", a) != starts.artifact("t", a)


# --- database: needs an isolated Postgres whose name ends in _test ---------------------------------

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
        yield connection
        connection.rollback()


def result(gameweek, generated, deadline, p_start=0.6, codes=(10, 11), fixtures=((1,), (2, 3))):
    players = pd.DataFrame({
        "player_code": list(codes), "p_start": p_start, "p_sub": 0.2, "p_none": 1 - p_start - 0.2,
        "p_full": p_start * 0.8, "p60_start": 0.8, "minutes_start": 80.0, "minutes_sub": 20.0,
        "expected_minutes": 52.0, "fixture_ids": [list(f) for f in fixtures]})
    return {"season": "2099-00", "target": gameweek, "players": players, "generated_at": generated,
            "deadline": deadline, "data_snapshot": generated, "artifact": f"a{gameweek}"}


@needs_db
def test_publishing_later_gameweeks_keeps_earlier_forecasts(conn):
    now = datetime.now(UTC)
    for gameweek in (15, 15, 16, 17):
        generated = now + timedelta(seconds=gameweek + len(conn.execute(
            "select 1 from minutes_forecasts where season = '2099-00'").fetchall()))
        assert starts.publish(conn, result(gameweek, generated, now + timedelta(days=gameweek)))["published"] == 2
    counts = dict(conn.execute("select gameweek, count(*) from minutes_forecasts where season = '2099-00' "
                               "group by gameweek").fetchall())
    assert counts == {15: 4, 16: 2, 17: 2}                       # two GW15 forecasts both kept
    latest = conn.execute("select distinct gameweek from nexus_minutes where season = '2099-00'").fetchall()
    assert latest == [(17,)]                                     # the website sees only the latest
    blank_double = dict(conn.execute("select player_code, fixture_count from minutes_forecasts "
                                     "where season = '2099-00' and gameweek = 17").fetchall())
    assert blank_double == {10: 1, 11: 2}


@needs_db
def test_the_ledger_refuses_updates_deletes_and_truncates(conn):
    now = datetime.now(UTC)
    starts.publish(conn, result(15, now, now + timedelta(days=1)))
    for statement in ("update minutes_forecasts set p_start = 1 where season = '2099-00'",
                      "delete from minutes_forecasts where season = '2099-00'",
                      "truncate minutes_forecasts"):
        conn.execute("savepoint s")
        with pytest.raises(psycopg.errors.RaiseException):
            conn.execute(statement)
        conn.execute("rollback to savepoint s")


@needs_db
def test_publish_refuses_a_passed_deadline(conn):
    now = datetime.now(UTC)
    out = starts.publish(conn, result(15, now - timedelta(days=2), now - timedelta(days=1)))
    assert out["published"] == 0
    assert conn.execute("select count(*) from minutes_forecasts where season = '2099-00'").fetchone() == (0,)


@needs_db
def test_ablation_reads_only_pre_deadline_forecasts(conn):
    from fpl_nexus.evaluate.ablation import pre_deadline_starts

    deadline = datetime(2099, 1, 10, 12, tzinfo=UTC)
    insert = """insert into minutes_forecasts (season, gameweek, player_code, generated_at, recorded_at, deadline_time,
                    model, artifact, fixture_count, p_start, p_sub, p_none, p60, p60_start, minutes_start,
                    minutes_sub, expected_minutes)
                values ('2099-00', 20, %s, %s, %s, %s, 'm', %s, 1, %s, 0.1, 0.1, 0.5, 0.8, 80, 20, 60)"""
    conn.execute(insert, (10, deadline - timedelta(days=1), deadline - timedelta(days=1), deadline, "v1", 0.5))
    conn.execute(insert, (10, deadline - timedelta(hours=2), deadline - timedelta(hours=2), deadline, "v2", 0.7))
    conn.execute(insert, (10, deadline + timedelta(hours=1), deadline + timedelta(hours=1), deadline, "v2", 0.95))
    conn.execute(insert, (11, deadline + timedelta(hours=1), deadline + timedelta(hours=1), deadline, "v2", 0.9))
    chosen = pre_deadline_starts(conn, "2099-00", 20, deadline)
    assert set(chosen) == {10}                                    # 11 only has a post-deadline forecast
    assert chosen[10]["p_start"] == 0.7 and chosen[10]["artifact"] == "v2"   # version traceable
