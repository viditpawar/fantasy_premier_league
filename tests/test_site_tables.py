"""The website has no sign-in (11 December 2026): every table it shows, personal ones included, is readable with its public key."""

import os
from importlib import resources

import psycopg
import pytest
from psycopg.conninfo import conninfo_to_dict

URL = os.environ.get("FPL_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="Isolated Postgres test URL not provided")
PERSONAL = ("managers", "manager_gameweek_history", "manager_picks", "advisor_suggestions", "manager_leagues",
            "league_standings", "league_rival_eo", "gameweek_briefs", "decision_scores")

# Stand-ins for what Supabase provisions: the API roles and auth.uid().
SUPABASE_STUBS = """
DO $$ BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'anon') THEN CREATE ROLE anon NOLOGIN; END IF;
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'authenticated') THEN CREATE ROLE authenticated NOLOGIN; END IF;
END $$;
CREATE SCHEMA IF NOT EXISTS auth;
CREATE OR REPLACE FUNCTION auth.uid() RETURNS uuid LANGUAGE sql STABLE
    AS $$ SELECT nullif(current_setting('request.jwt.claim.sub', true), '')::uuid $$;
"""


@pytest.fixture
def conn():
    if not conninfo_to_dict(URL).get("dbname", "").endswith("_test"):
        pytest.fail("Database tests require a dedicated database whose name ends in _test.")
    schema = resources.files("fpl_nexus.db").joinpath("schema.sql").read_text()
    with psycopg.connect(URL, connect_timeout=15) as connection:
        connection.execute(SUPABASE_STUBS)
        connection.execute(schema)
        connection.execute(schema)                      # re-applying keeps them readable
        connection.execute("GRANT USAGE ON SCHEMA public TO anon, authenticated")
        # Supabase grants every API role SELECT on every table; row-level security is the only barrier.
        connection.execute("GRANT SELECT ON ALL TABLES IN SCHEMA public TO anon, authenticated")
        connection.execute("insert into managers (team_id, name) values (99099, 'Site XI')")
        connection.execute("insert into gameweeks (season, id, name) values ('2099-00', 1, 'GW1')")
        yield connection
        connection.rollback()


def visible(conn, role: str, table: str) -> int:
    with conn.transaction(force_rollback=True):
        conn.execute(f"set local role {role}")
        return conn.execute(f"select count(*) from {table}").fetchone()[0]


def test_personal_tables_are_readable_with_the_public_key(conn):
    for table in PERSONAL:
        policies = {name for (name,) in conn.execute("select policyname from pg_policies where tablename = %s", (table,))}
        assert "public_read" in policies and "owner_read" not in policies, table
    assert visible(conn, "anon", "managers") >= 1
    assert visible(conn, "anon", "gameweeks") >= 1


def test_every_public_table_also_covers_signed_in_sessions(conn):
    """A Supabase session uses the authenticated role, so every public_read policy covers both roles."""
    assert visible(conn, "authenticated", "managers") >= 1
    anon_only = conn.execute(
        """select tablename from pg_policies where schemaname = 'public' and policyname = 'public_read'
           and not ('authenticated' = any(roles))""").fetchall()
    assert anon_only == []


def test_owner_list_stays_closed(conn):
    assert visible(conn, "anon", "private_owners") == 0
