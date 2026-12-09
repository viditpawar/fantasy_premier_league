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

import argparse
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

UK = ZoneInfo("Europe/London")
OFFICIAL_PRICE_SOURCE = "fpl-price-progress"
PRICE_PROGRESS = ("price_change_percent", "price_change_hourly_rate", "price_change_projections",
                  "price_change_locked_until", "price_change_calibrating")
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


def complete_prices(bootstrap: dict) -> bool:
    elements = bootstrap.get("elements", [])
    codes = {e["code"] for e in elements if isinstance(e.get("now_cost"), int) and e["now_cost"] > 0}
    return bool(elements) and len(codes) == len(elements)


def capture_deadline_transfers(conn, client, season: str, clock=lambda: datetime.now(UTC)) -> tuple[bool, str]:
    """Capture an official price endpoint independently of the training pipeline."""
    from fpl_nexus.evaluate.ledger import open_deadline
    from fpl_nexus.models.prices import endpoint, near_deadline

    now = clock()
    deadline = open_deadline(conn, season)
    if not deadline or not near_deadline(now, deadline[1]):
        return False, "Outside the two-hour price observation window."
    if not conn.execute("select pg_try_advisory_xact_lock(1302614092, 3)").fetchone()[0]:
        return False, "Another deadline price capture is running."
    week, due = deadline
    if endpoint(conn, season, week, due, now - timedelta(minutes=20)):
        return True, f"GW{week} already has a recent complete price observation."
    bootstrap = client.bootstrap_static()
    actual = clock()
    event = next((e for e in bootstrap.get("events", []) if e.get("is_next")), None)
    if (not event or not event.get("deadline_time") or int(event["id"]) != week
            or datetime.fromisoformat(event["deadline_time"]) != due or not near_deadline(actual, due)):
        return False, "The official next deadline changed or passed before the observation."
    if not complete_prices(bootstrap):
        return False, "The official price snapshot is incomplete."
    captured = record_transfers(conn, season, bootstrap, actual)
    return True, f"GW{week} price observation: {captured} players at {actual.isoformat()}."


def overnight_slot(moment: datetime) -> str | None:
    """Stable civil-time brackets around overnight price updates."""
    hour = moment.astimezone(UK).hour
    if 20 <= hour:
        return "evening"
    if 5 <= hour < 10:
        return "morning"
    return None


def record_price_progress(conn, season: str, deadline: tuple, bootstrap: dict, observed: datetime) -> int:
    """Freeze FPL's published overnight price indications as a prospective baseline."""
    from fpl_nexus.evaluate import forecast_runs

    evening = observed.astimezone(UK)
    midnight = (evening + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    rows = sorted([[e["code"], e["now_cost"], *(e.get(key) for key in PRICE_PROGRESS)]
                   for e in bootstrap["elements"] if e.get("price_change_percent") is not None])
    if not rows:
        return 0
    archive = forecast_runs.append(
        conn, season, OFFICIAL_PRICE_SOURCE, deadline, [deadline[0]], rows,
        model_version="fpl-public-price-progress-v1",
        configuration={"columns": ["player_code", "now_cost", *PRICE_PROGRESS]},
        input_details={"price_update_uk": midnight.isoformat()},
        information_cutoff=observed, origin="official-bootstrap",
    )
    return len(rows) if archive else 0


def capture_overnight_transfers(conn, client, season: str, clock=lambda: datetime.now(UTC)) -> str:
    """Save a full live observation in one of the overnight brackets."""
    from fpl_nexus.evaluate.ledger import open_deadline

    now = clock()
    slot = overnight_slot(now)
    if slot is None:
        return "Outside the overnight price observation slots."
    slot_start = now.astimezone(UK).replace(hour=20 if slot == "evening" else 5, minute=0, second=0, microsecond=0)
    if not conn.execute("select pg_try_advisory_xact_lock(1302614092, 3)").fetchone()[0]:
        return "Another independent price capture is running."
    deadline = open_deadline(conn, season)
    stored = deadline and conn.execute(
        """select 1 from transfer_flow_batches where season=%s and gameweek=%s and deadline_time=%s
           and taken_at >= %s and recorded_at < deadline_time and player_count > 0 limit 1""",
        (season, *deadline, slot_start),
    ).fetchone()
    missing_progress = slot == "evening" and not conn.execute(
        """select 1 from forecast_runs where season=%s and source=%s and information_cutoff >= %s limit 1""",
        (season, OFFICIAL_PRICE_SOURCE, slot_start),
    ).fetchone()
    if stored and not missing_progress:
        return f"GW{deadline[0]} already has a complete {slot} price observation."
    bootstrap = client.bootstrap_static()
    observed = clock()
    event = next((e for e in bootstrap.get("events", []) if e.get("is_next") and e.get("deadline_time")), None)
    if overnight_slot(observed) != slot or not event:
        return "No open official deadline was observed in the overnight slot."
    official_deadline = int(event["id"]), datetime.fromisoformat(event["deadline_time"])
    if observed >= official_deadline[1]:
        return "The official deadline passed before the overnight observation."
    if not complete_prices(bootstrap):
        return "The official price snapshot is incomplete."
    captured = record_transfers(conn, season, bootstrap, observed)
    progress = record_price_progress(conn, season, official_deadline, bootstrap, observed) if missing_progress else 0
    message = f"GW{event['id']} {slot} price observation: {captured} players at {observed.isoformat()}."
    return f"{message} Official price progress archived for {progress} players." if progress else message


def main() -> None:
    from fpl_nexus.api.fpl_client import FPLClient
    from fpl_nexus.config import current_season
    from fpl_nexus.db.connection import get_connection

    parser = argparse.ArgumentParser(description="Record FPL player snapshots.")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--deadline-only", action="store_true", help="capture a complete price batch near the deadline")
    modes.add_argument("--overnight", action="store_true", help="capture a morning or evening price observation")
    args = parser.parse_args()
    season = current_season()
    if args.overnight:
        with get_connection() as conn:
            print(capture_overnight_transfers(conn, FPLClient(), season))
        return
    if args.deadline_only:
        with get_connection() as conn:
            captured, message = capture_deadline_transfers(conn, FPLClient(), season)
        print(message)
        if output := os.environ.get("GITHUB_OUTPUT"):
            with Path(output).open("a", encoding="utf-8") as stream:
                stream.write(f"price_window={'true' if captured else 'false'}\n")
        return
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
