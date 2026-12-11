"""Personal tables are owner-only (audit V7): anon reads nothing, a stranger nothing, the listed owner everything."""

import os
import uuid
from importlib import resources

import psycopg
import pytest
from psycopg.conninfo import conninfo_to_dict

URL = os.environ.get("FPL_TEST_DATABASE_URL")
needs_db = pytest.mark.skipif(not URL, reason="Isolated Postgres test URL not provided")
OWNER, STRANGER = uuid.UUID(int=1), uuid.UUID(int=2)
PERSONAL = ("managers", "manager_gameweek_history", "manager_picks", "advisor_suggestions", "manager_leagues",
            "league_standings", "league_rival_eo", "gameweek_briefs", "decision_scores")

# Stand-ins for what Supabase provisions: the API roles and auth.uid() from the request's JWT.
SUPABASE_STUBS = """
DO $$ BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'anon') THEN CREATE ROLE anon NOLOGIN; END IF;
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'authenticated') THEN CREATE ROLE authenticated NOLOGIN; END IF;
END $$;
CREATE SCHEMA IF NOT EXISTS auth;
CREATE OR REPLACE FUNCTION auth.uid() RETURNS uuid LANGUAGE sql STABLE
    AS $$ SELECT nullif(current_setting('request.jwt.claim.sub', true), '')::uuid $$;
GRANT USAGE ON SCHEMA auth TO anon, authenticated;
GRANT EXECUTE ON FUNCTION auth.uid() TO anon, authenticated;
"""


@pytest.fixture
def conn():
    if not conninfo_to_dict(URL).get("dbname", "").endswith("_test"):
        pytest.fail("Database tests require a dedicated database whose name ends in _test.")
    schema = resources.files("fpl_nexus.db").joinpath("schema.sql").read_text()
    with psycopg.connect(URL, connect_timeout=15) as connection:
        connection.execute(SUPABASE_STUBS)
        connection.execute(schema)
        connection.execute(schema)                      # re-applying never reopens a personal table
        connection.execute("GRANT USAGE ON SCHEMA public TO anon, authenticated")
        # Supabase grants every API role SELECT on every table; row-level security is the only barrier.
        connection.execute("GRANT SELECT ON ALL TABLES IN SCHEMA public TO anon, authenticated")
        connection.execute("insert into private_owners (user_id) values (%s)", (OWNER,))
        connection.execute("insert into managers (team_id, name) values (99099, 'Private XI')")
        connection.execute("insert into gameweeks (season, id, name) values ('2099-00', 1, 'GW1')")
        yield connection
        connection.rollback()


def visible(conn, role: str, table: str, user: uuid.UUID | None = None) -> int:
    with conn.transaction(force_rollback=True):
        conn.execute(f"set local role {role}")
        conn.execute("select set_config('request.jwt.claim.sub', %s, true)", (str(user) if user else "",))
        return conn.execute(f"select count(*) from {table}").fetchone()[0]


@needs_db
def test_personal_tables_are_closed_to_anon_and_strangers_and_open_to_the_owner(conn):
    for table in PERSONAL:
        policies = {name for (name,) in conn.execute("select policyname from pg_policies where tablename = %s", (table,))}
        assert "public_read" not in policies and "owner_read" in policies, table
    assert visible(conn, "anon", "managers") == 0
    assert visible(conn, "authenticated", "managers", STRANGER) == 0
    assert visible(conn, "authenticated", "managers", OWNER) >= 1


@needs_db
def test_public_football_data_stays_readable_anonymously(conn):
    assert visible(conn, "anon", "gameweeks") >= 1
    assert visible(conn, "anon", "private_owners") == 0


@needs_db
def test_signed_in_users_can_still_read_public_football_data(conn):
    """A signed-in session uses the authenticated role, not anon: every public table must cover both.

    Regression: on 10 December the owner's signed-in site read nothing at all from public tables.
    """
    assert visible(conn, "authenticated", "gameweeks", OWNER) >= 1
    assert visible(conn, "authenticated", "gameweeks", STRANGER) >= 1
    anon_only = conn.execute(
        """select tablename from pg_policies where schemaname = 'public' and policyname = 'public_read'
           and not ('authenticated' = any(roles))""").fetchall()
    assert anon_only == [], f"public tables closed to signed-in users: {anon_only}"
