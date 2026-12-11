"""Local copies of large query results, reused only when the database confirms they are current.

Training, backtests and the advisor read the full player history again and
again; on the free Supabase plan those downloads are the egress that runs out.
`fetch` asks the database for a fingerprint of the rows a query would return
(a count and an MD5 of every row's text, computed on the server, so one row
crosses the network). A stored copy with the same fingerprint is exactly what
the query would send, so it is returned instead; otherwise the rows are
downloaded, each with its digest, and stored with
the fingerprint of exactly those rows. Rows keep the order they were
downloaded in, so callers that need an order must ask for one (as they must
anyway).

Copies live in `FPL_QUERY_CACHE` (default: the user's local app-data folder),
keyed by database, query and parameters. `FPL_QUERY_CACHE=off` turns it off.
The training workflow keeps the folder in the Actions cache, which other
workflows of this public repository can read: route only public football
tables through `fetch`, never the personal (owner-only) ones.
"""

import hashlib
import os
import pickle
import tempfile
from pathlib import Path

import psycopg
from psycopg.rows import dict_row, tuple_row

FORMAT = 1
FINGERPRINT = """
    select count(*)::bigint, md5(coalesce(string_agg(q.digest, '' order by q.digest collate "C"), ''))
    from (select md5(r::text) as digest from ({query}
) r) q
"""
# The rows with each row's digest: the stored fingerprint is computed from the
# very rows stored, so a change between the check and the download cannot
# leave a copy that claims to be current.
DOWNLOAD = """select r.*, md5(r::text) from ({query}
) r"""


def directory() -> Path | None:
    setting = os.environ.get("FPL_QUERY_CACHE", "").strip()
    if setting.lower() in {"off", "0", "false", "no"}:
        return None
    if setting:
        return Path(setting)
    base = os.environ.get("LOCALAPPDATA")
    return Path(base) / "FPLNexus" / "query-cache" if base else Path.home() / ".cache" / "fpl-nexus" / "queries"


def _key(conn, query: str, params) -> str:
    info = conn.info
    where = f"{info.host}|{info.port}|{info.dbname}|{info.user}"
    return hashlib.sha256(f"{FORMAT}\n{where}\n{query}\n{params!r}".encode()).hexdigest()


def fingerprint(conn, query: str, params=()) -> tuple[int, str]:
    with conn.cursor(row_factory=tuple_row) as cur:
        count, digest = cur.execute(FINGERPRINT.format(query=query), params).fetchone()
    return int(count), digest


def fetch(conn, query: str, params=()) -> tuple[list[str], list[tuple]]:
    """(column names, rows) for `query`, from the local copy when the database says it is current."""
    folder = directory()
    if folder is None or not isinstance(conn, psycopg.Connection):  # off, or a stand-in connection
        return _download(conn, query, params)
    path = folder / f"{_key(conn, query, params)}.pickle"
    current = fingerprint(conn, query, params)
    if path.exists():
        try:
            stored = pickle.loads(path.read_bytes())
            if stored["fingerprint"] == current:
                return stored["columns"], stored["rows"]
        except (OSError, pickle.UnpicklingError, EOFError, KeyError, TypeError):
            pass  # a damaged copy is downloaded again
    with conn.cursor(row_factory=tuple_row) as cur:
        cur.execute(DOWNLOAD.format(query=query), params)
        fetched = cur.fetchall()
        columns = [column.name for column in cur.description][:-1]
    rows = [row[:-1] for row in fetched]
    digests = sorted(row[-1] for row in fetched)
    stored = (len(rows), hashlib.md5("".join(digests).encode()).hexdigest())
    _store(path, {"fingerprint": stored, "columns": columns, "rows": rows})
    return columns, rows


def fetch_dicts(conn, query: str, params=()) -> list[dict]:
    if not isinstance(conn, psycopg.Connection):  # a stand-in connection answers as before
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(query, params)
            return cur.fetchall()
    columns, rows = fetch(conn, query, params)
    return [dict(zip(columns, row, strict=True)) for row in rows]


def _download(conn, query: str, params) -> tuple[list[str], list[tuple]]:
    if not isinstance(conn, psycopg.Connection):
        return [], conn.execute(query, params).fetchall()
    with conn.cursor(row_factory=tuple_row) as cur:
        cur.execute(query, params)
        rows = cur.fetchall()
        columns = [column.name for column in cur.description]
    return columns, rows


def _store(path: Path, content: dict) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, suffix=".tmp") as handle:
            handle.write(pickle.dumps(content, protocol=pickle.HIGHEST_PROTOCOL))
        Path(handle.name).replace(path)
    except OSError:
        pass  # caching is an optimisation; a read-only disk just means no copy
