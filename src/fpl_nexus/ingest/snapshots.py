"""Timestamped player snapshots (FPL Nexus): availability, news, set pieces and price.

The `players` table keeps only the latest values, so yesterday's injury news or
last month's penalty order is lost on every ingest. This module appends a row
to `player_snapshots` whenever a tracked field changes. Any model can then ask
what was known before a deadline. History cannot be rebuilt later, so the live
ingest records snapshots from now on.

Tracked fields (from FPL's bootstrap-static): status, news, news_added,
chance of playing this and next round, penalty, corner/indirect free kick and
direct free kick order, and price. Ownership is stored with each row but does
not by itself create one.

    python -m fpl_nexus.ingest.snapshots   # take a snapshot now
"""

from __future__ import annotations

from datetime import UTC, datetime

TRACKED = (
    "status", "news", "news_added", "chance_of_playing_this_round", "chance_of_playing_next_round",
    "penalties_order", "corners_and_indirect_freekicks_order", "direct_freekicks_order", "now_cost",
)
COLUMNS = ("player_code", "player_id", *TRACKED, "selected_by_percent")


def _value(element: dict, name: str):
    value = element.get(name)
    if name == "news":
        return value or ""
    if name == "selected_by_percent":
        try:
            return float(value)
        except (TypeError, ValueError):
            return None
    return value


def snapshot_rows(bootstrap: dict) -> list[dict]:
    """One row per player with every tracked field, as FPL publishes it now."""
    return [{"player_code": e["code"], "player_id": e["id"], **{n: _value(e, n) for n in COLUMNS[2:]}}
            for e in bootstrap["elements"]]


def _comparable(name: str, value):
    if name == "news_added" and value is not None:
        # The database returns a datetime; FPL sends an ISO string.
        return value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    return value


def changed(rows: list[dict], latest: dict[int, dict]) -> list[dict]:
    """Rows whose tracked fields differ from the player's latest stored snapshot."""
    return [row for row in rows
            if row["player_code"] not in latest
            or any(_comparable(n, row[n]) != _comparable(n, latest[row["player_code"]].get(n)) for n in TRACKED)]


def latest_snapshots(conn, season: str) -> dict[int, dict]:
    names = ", ".join(TRACKED)
    rows = conn.execute(
        f"""
        select distinct on (player_code) player_code, {names}
        from player_snapshots
        where season = %s
        order by player_code, taken_at desc
        """,
        (season,),
    ).fetchall()
    return {row[0]: dict(zip(TRACKED, row[1:])) for row in rows}


def record(conn, season: str, bootstrap: dict, taken_at: datetime | None = None) -> dict:
    """Append a snapshot for every player whose tracked fields changed."""
    taken_at = taken_at or datetime.now(UTC)
    rows = changed(snapshot_rows(bootstrap), latest_snapshots(conn, season))
    if rows:
        names = ", ".join(COLUMNS)
        marks = ", ".join(["%s"] * (len(COLUMNS) + 2))
        conn.cursor().executemany(
            f"INSERT INTO player_snapshots (season, taken_at, {names}) VALUES ({marks}) "
            "ON CONFLICT (season, player_code, taken_at) DO NOTHING",
            [(season, taken_at, *(row[n] for n in COLUMNS)) for row in rows],
        )
    return {"season": season, "players": len(bootstrap["elements"]), "recorded": len(rows)}


# Transfer flow for a nightly price-change model: FPL's running totals for the
# current gameweek. Every player is kept (about 700 rows an ingest). Until
# 6 Dec 2026 only the 150 biggest movers were, which misses the start of a move
# (audit V11); those earlier rows are a biased sample.
TRANSFER_PLAYERS = None


def transfer_rows(bootstrap: dict, limit: int | None = TRANSFER_PLAYERS) -> list[dict]:
    """Every player's transfers this gameweek, with price and ownership, largest net movers first.

    `limit` keeps only the biggest movers; the ingest keeps everyone.
    """
    rows = [{"player_code": e["code"], "transfers_in": int(e.get("transfers_in_event") or 0),
             "transfers_out": int(e.get("transfers_out_event") or 0), "now_cost": e.get("now_cost"),
             "selected_by_percent": _value(e, "selected_by_percent"),
             "cost_change_event": e.get("cost_change_event")} for e in bootstrap["elements"]]
    rows.sort(key=lambda r: (-abs(r["transfers_in"] - r["transfers_out"]), r["player_code"]))
    return rows if limit is None else rows[:limit]


def record_transfers(conn, season: str, bootstrap: dict, taken_at: datetime | None = None) -> int:
    """Append this ingest's transfer flow for every player."""
    taken_at = taken_at or datetime.now(UTC)
    rows = transfer_rows(bootstrap)
    conn.cursor().executemany(
        """INSERT INTO player_transfer_flow (season, taken_at, player_code, transfers_in, transfers_out, now_cost,
               selected_by_percent, cost_change_event)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT (season, player_code, taken_at) DO NOTHING""",
        [(season, taken_at, r["player_code"], r["transfers_in"], r["transfers_out"], r["now_cost"],
          r["selected_by_percent"], r["cost_change_event"]) for r in rows])
    event = next((e for e in bootstrap.get("events", []) if e.get("is_next")), None)
    if rows and TRANSFER_PLAYERS is None and event and event.get("deadline_time"):
        conn.execute(
            """insert into transfer_flow_batches (season, taken_at, gameweek, deadline_time, player_count)
               values (%s, %s, %s, %s, %s) on conflict do nothing""",
            (season, taken_at, event["id"], event["deadline_time"], len(rows)))
    return len(rows)


def main() -> None:
    from fpl_nexus.api.fpl_client import FPLClient
    from fpl_nexus.config import current_season
    from fpl_nexus.db.connection import get_connection

    season = current_season()
    bootstrap = FPLClient().bootstrap_static()
    taken_at = datetime.now(UTC)
    with get_connection() as conn:
        result = record(conn, season, bootstrap, taken_at)
        flow = record_transfers(conn, season, bootstrap, taken_at)
        conn.commit()
    print(f"Snapshots: {result['recorded']} of {result['players']} players changed and were recorded; "
          f"transfer flow for {flow}.")


if __name__ == "__main__":
    main()
