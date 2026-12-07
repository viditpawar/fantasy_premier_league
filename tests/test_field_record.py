"""The field's EO is recorded once per deadline (audit R6): totals only, append-only."""

import os
from datetime import UTC, datetime, timedelta
from importlib import resources

import psycopg
import pytest
from psycopg.conninfo import conninfo_to_dict

from fpl_nexus.advisor import field

URL = os.environ.get("FPL_TEST_DATABASE_URL")
needs_db = pytest.mark.skipif(not URL, reason="Isolated Postgres test URL not provided")
SEASON = "2099-00"
DEADLINE = datetime(2099, 12, 5, 11, tzinfo=UTC)


class FakeClient:
    """Four managers: two captain player 10, one captains 11 on a Triple Captain, one plays a Free Hit."""

    def classic_league_standings(self, league, page):
        return {"standings": {"results": [{"entry": n} for n in (1, 2, 3, 4)]}}

    def entry_picks(self, entry, gameweek):
        captain = 11 if entry == 3 else 10
        multipliers = {10: 1, 11: 1, 12: 0}
        multipliers[captain] = 3 if entry == 3 else 2
        return {"active_chip": "3xc" if entry == 3 else "freehit" if entry == 4 else None,
                "picks": [{"element": e, "multiplier": m} for e, m in multipliers.items()]}


@pytest.fixture
def conn(monkeypatch):
    monkeypatch.setattr(field, "PAUSE", 0)
    monkeypatch.setattr(field, "SIZE", 4)
    monkeypatch.setattr(field, "_store", lambda gameweek, size, result: None)
    if not conninfo_to_dict(URL).get("dbname", "").endswith("_test"):
        pytest.fail("Database tests require a dedicated database whose name ends in _test.")
    schema = resources.files("fpl_nexus.db").joinpath("schema.sql").read_text()
    with psycopg.connect(URL, connect_timeout=15) as connection:
        connection.execute(
            "DO $$ BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'anon') THEN CREATE ROLE anon NOLOGIN; END IF; END $$;")
        connection.execute(schema)
        connection.execute("insert into gameweeks (season, id, name, deadline_time) values (%s, 14, 'GW14', %s)",
                           (SEASON, DEADLINE))
        yield connection
        connection.rollback()


@needs_db
def test_the_field_is_recorded_once_and_only_after_the_deadline(conn):
    client = FakeClient()
    early = field.record(conn, client, SEASON, 14, DEADLINE + timedelta(minutes=20), size=4, log=lambda *_: None)
    assert early["recorded"] is False and "too soon" in early["reason"]
    done = field.record(conn, client, SEASON, 14, DEADLINE + timedelta(hours=2), size=4, log=lambda *_: None)
    assert done["recorded"] and done["managers"] == 4
    rows = {p: (float(eo), float(owned), float(cap)) for p, eo, owned, cap in conn.execute(
        "select player_id, eo, owned, captained from field_eo where season = %s and gameweek = 14", (SEASON,))}
    assert rows[10] == (175.0, 100.0, 75.0)            # 2+2+1+2 over four managers; three captained him
    assert rows[11] == (150.0, 100.0, 25.0)            # 1+1+3+1
    assert rows[12] == (0.0, 100.0, 0.0)               # benched by everyone
    sample = conn.execute("select managers, chips from field_samples where season = %s", (SEASON,)).fetchone()
    assert sample[0] == 4 and sample[1] == {"3xc": 1, "freehit": 1}
    again = field.record(conn, client, SEASON, 14, DEADLINE + timedelta(hours=30), size=4, log=lambda *_: None)
    assert again == {"gameweek": 14, "recorded": False, "reason": "already recorded"}


@needs_db
def test_recorded_field_rows_cannot_be_changed(conn):
    field.record(conn, FakeClient(), SEASON, 14, DEADLINE + timedelta(hours=2), size=4, log=lambda *_: None)
    with pytest.raises(psycopg.errors.RaiseException, match="append-only"):
        conn.execute("update field_eo set eo = 0 where season = %s", (SEASON,))
