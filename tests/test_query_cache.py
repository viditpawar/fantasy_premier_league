"""db.cache: a stored result is reused only while the database's fingerprint of the query matches it."""

import os
import pickle
from datetime import UTC, datetime
from decimal import Decimal

import psycopg
import pytest
from psycopg.conninfo import conninfo_to_dict

from fpl_nexus.db import cache

URL = os.environ.get("FPL_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="Isolated Postgres test URL not provided")
QUERY = """select id, name, xg, kickoff, id as id  -- duplicate name and a trailing comment
from cache_probe where season = %s order by id desc
"""


@pytest.fixture
def conn(tmp_path, monkeypatch):
    if not conninfo_to_dict(URL).get("dbname", "").endswith("_test"):
        pytest.fail("Database tests require a dedicated database whose name ends in _test.")
    monkeypatch.setenv("FPL_QUERY_CACHE", str(tmp_path))
    with psycopg.connect(URL, connect_timeout=15) as connection:
        connection.execute("create temp table cache_probe (season text, id int, name text, xg numeric, kickoff timestamptz)")
        connection.execute("""insert into cache_probe values
            ('a', 1, 'One', 0.25, '2026-12-01 12:30+00'), ('a', 2, null, null, null),
            ('a', 3, 'Thr''ee', 1.10, '2026-12-02 15:00+00'), ('b', 4, 'Four', 0.5, null)""")
        yield connection


def stored_files(tmp_path):
    return sorted(tmp_path.glob("*.pickle"))


def test_first_read_matches_the_database_and_the_copy_is_reused(conn, tmp_path):
    direct = conn.execute(QUERY, ("a",)).fetchall()
    columns, rows = cache.fetch(conn, QUERY, ("a",))
    assert rows == direct and [r[0] for r in rows] == [3, 2, 1]
    assert columns == ["id", "name", "xg", "kickoff", "id"]
    assert rows[2][2] == Decimal("0.25") and rows[2][3] == datetime(2026, 12, 1, 12, 30, tzinfo=UTC)
    [path] = stored_files(tmp_path)
    stored = pickle.loads(path.read_bytes())
    assert stored["fingerprint"] == cache.fingerprint(conn, QUERY, ("a",))  # server and local digests agree
    stored["rows"] = [("from the copy",)]
    path.write_bytes(pickle.dumps(stored))
    assert cache.fetch(conn, QUERY, ("a",))[1] == [("from the copy",)]


def test_any_change_to_the_rows_downloads_them_again(conn):
    cache.fetch(conn, QUERY, ("a",))
    conn.execute("update cache_probe set xg = 0.26 where id = 1")             # same count, one value
    assert cache.fetch(conn, QUERY, ("a",))[1] == conn.execute(QUERY, ("a",)).fetchall()
    conn.execute("delete from cache_probe where id = 2")
    assert [r[0] for r in cache.fetch(conn, QUERY, ("a",))[1]] == [3, 1]


def test_parameters_are_kept_apart(conn, tmp_path):
    assert [r[0] for r in cache.fetch(conn, QUERY, ("a",))[1]] == [3, 2, 1]
    assert [r[0] for r in cache.fetch(conn, QUERY, ("b",))[1]] == [4]
    assert cache.fetch(conn, QUERY, ("c",)) == (["id", "name", "xg", "kickoff", "id"], [])
    assert len(stored_files(tmp_path)) == 3


def test_damaged_copy_is_replaced(conn, tmp_path):
    cache.fetch(conn, QUERY, ("a",))
    [path] = stored_files(tmp_path)
    path.write_bytes(b"not a pickle")
    assert cache.fetch(conn, QUERY, ("a",))[1] == conn.execute(QUERY, ("a",)).fetchall()
    assert pickle.loads(path.read_bytes())["rows"]


def test_off_switch_reads_directly_and_stores_nothing(conn, tmp_path, monkeypatch):
    monkeypatch.setenv("FPL_QUERY_CACHE", "off")
    assert cache.fetch_dicts(conn, "select id, name from cache_probe where season = %s order by id", ("b",)) == [
        {"id": 4, "name": "Four"}]
    assert stored_files(tmp_path) == []
