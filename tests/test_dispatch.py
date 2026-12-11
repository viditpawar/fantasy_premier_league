"""Supabase dispatcher (db/dispatch.sql): which jobs are due when, what is sent, and who may run it."""

import os
from datetime import UTC, datetime, timedelta
from importlib import resources

import psycopg
import pytest
from psycopg.conninfo import conninfo_to_dict

from fpl_nexus.db import dispatch

URL = os.environ.get("FPL_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="Isolated Postgres test URL not provided")
DEADLINE = datetime(2099, 1, 9, 18, 30, tzinfo=UTC)

# Stand-ins for Supabase's Vault and pg_net, inside the test transaction.
STUBS = """
DO $$ BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'anon') THEN CREATE ROLE anon NOLOGIN; END IF;
END $$;
CREATE SCHEMA IF NOT EXISTS vault;
CREATE TABLE IF NOT EXISTS vault.stub_secrets (name text, decrypted_secret text);
CREATE OR REPLACE VIEW vault.decrypted_secrets AS SELECT name, decrypted_secret FROM vault.stub_secrets;
CREATE SCHEMA IF NOT EXISTS net;
CREATE TABLE IF NOT EXISTS net._http_response (id bigint, status_code int, error_msg text);
CREATE TABLE IF NOT EXISTS net.stub_requests (id bigserial, url text, body jsonb, headers jsonb);
CREATE OR REPLACE FUNCTION net.http_post(url text, body jsonb, headers jsonb, timeout_milliseconds int)
    RETURNS bigint LANGUAGE sql AS
    $$ INSERT INTO net.stub_requests (url, body, headers) VALUES (url, body, headers) RETURNING id $$;
"""


@pytest.fixture
def conn():
    if not conninfo_to_dict(URL).get("dbname", "").endswith("_test"):
        pytest.fail("Database tests require a dedicated database whose name ends in _test.")
    schema = resources.files("fpl_nexus.db").joinpath("schema.sql").read_text()
    with psycopg.connect(URL, connect_timeout=15) as connection:
        connection.execute(
            "DO $$ BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'anon') THEN CREATE ROLE anon NOLOGIN; END IF; END $$;")
        connection.execute(schema)
        connection.execute(STUBS)
        connection.execute(dispatch.sql())
        dispatch.lock_down(connection)
        connection.execute("insert into gameweeks (season, id, name, deadline_time) values ('2099-00', 20, 'GW20', %s)",
                           (DEADLINE,))
        yield connection
        connection.rollback()


def due(conn, at):
    return conn.execute("select fpl_ops.due_jobs(%s)", (at,)).fetchone()[0]


def test_jobs_follow_the_workflow_slots_and_prices_only_in_the_deadline_window(conn):
    assert due(conn, datetime(2099, 1, 9, 9, 20, tzinfo=UTC)) == ["news"]
    assert due(conn, datetime(2099, 1, 9, 9, 22, 40, tzinfo=UTC)) == ["news"]          # a late start keeps its slot
    assert due(conn, datetime(2099, 1, 9, 9, 35, tzinfo=UTC)) == ["hourly"]
    assert due(conn, datetime(2099, 1, 9, 20, 25, tzinfo=UTC)) == ["overnight"]
    assert due(conn, datetime(2099, 1, 9, 9, 25, tzinfo=UTC)) == []
    assert due(conn, datetime(2099, 1, 9, 15, 45, tzinfo=UTC)) == []                    # 2 h 45 min before
    assert due(conn, datetime(2099, 1, 9, 16, 15, tzinfo=UTC)) == ["prices"]            # 2 h 15 min before
    assert due(conn, datetime(2099, 1, 9, 18, 15, tzinfo=UTC)) == ["prices"]
    assert due(conn, datetime(2099, 1, 9, 18, 45, tzinfo=UTC)) == []                    # after the deadline
    window = DEADLINE - timedelta(hours=2, minutes=20)
    assert conn.execute("select fpl_ops.price_window_open(%s), fpl_ops.price_window_open(%s)",
                        (window, window - timedelta(seconds=1))).fetchone() == (True, False)


def test_a_dispatch_reads_vault_at_call_time_and_asks_github_for_one_job(conn):
    assert conn.execute("select fpl_ops.dispatch('hourly')").fetchone()[0] is None
    assert conn.execute("select note from fpl_ops.dispatches").fetchone()[0].startswith("not configured")
    conn.execute("insert into vault.stub_secrets values ('github_dispatch_token', 'tok'), "
                 "('github_dispatch_repo', 'someone/somerepo')")
    assert conn.execute("select fpl_ops.tick(%s)", (datetime(2099, 1, 9, 16, 15, tzinfo=UTC),)).fetchone()[0] == [
        "prices"]
    url, body, headers = conn.execute("select url, body, headers from net.stub_requests").fetchone()
    assert url == "https://api.github.com/repos/someone/somerepo/actions/workflows/evidence.yml/dispatches"
    assert body == {"ref": "main", "inputs": {"job": "prices"}}
    assert headers["Authorization"] == "Bearer tok" and headers["Accept"] == "application/vnd.github+json"
    assert conn.execute("select job, request_id is not null from fpl_ops.recent_dispatches limit 1").fetchone() == (
        "prices", True)
    with pytest.raises(psycopg.errors.RaiseException):
        conn.execute("select fpl_ops.dispatch('anything')")


def test_api_roles_cannot_reach_the_dispatcher(conn):
    conn.execute("SET LOCAL ROLE anon")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        conn.execute("select fpl_ops.dispatch('hourly')")
