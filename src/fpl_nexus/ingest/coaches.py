"""Each Premier League club's head coach, from football-data.org (audit R12).

The free tier names every club's current coach but leaves the contract dates
empty, so it gives no appointment dates and no history. Each run records every
club's coach in `club_coaches` (append-only, one row per club per run). A
change is then known to lie between the last observation of one coach and the
first of the next; the closer together the runs, the narrower that window.
Changes before the first run (6 December 2026) are not known, and nothing here
guesses them.

Clubs are matched to FPL's stable club codes the same way as the calendar
ingest, through this season's Premier League kickoffs. Needs
FOOTBALL_DATA_API_KEY in `.env`; without it the run is skipped.

    python -m fpl_nexus.ingest.coaches
"""

from __future__ import annotations

import os
from datetime import UTC, datetime

from fpl_nexus.ingest.calendar import Client, club_map, fpl_fixtures, season_year

CLUBS = 20


def observations(teams: list[dict], mapping: dict[int, int], season: str, observed_at: datetime) -> list[dict]:
    """One row per matched club: its coach's id and name as the source gives them (either may be missing)."""
    rows = []
    for team in teams:
        code = mapping.get(team.get("id"))
        if code is None:
            continue
        coach = team.get("coach") or {}
        rows.append({"season": season, "club_code": code, "observed_at": observed_at,
                     "coach_id": coach.get("id"), "coach_name": coach.get("name")})
    return rows


def store(conn, rows: list[dict]) -> int:
    if rows:
        conn.cursor().executemany(
            """insert into club_coaches (season, club_code, observed_at, coach_id, coach_name)
               values (%(season)s, %(club_code)s, %(observed_at)s, %(coach_id)s, %(coach_name)s)""", rows)
    return len(rows)


def ingest(conn, client: Client, season: str, now: datetime | None = None, log=print) -> int:
    year = season_year(season)
    league = client.get(f"/competitions/PL/matches?season={year}")["matches"]
    mapping, _ = club_map(league, fpl_fixtures(conn, season))
    teams = client.get(f"/competitions/PL/teams?season={year}")["teams"]
    rows = observations(teams, mapping, season, now or datetime.now(UTC))
    if len(rows) != CLUBS:
        raise ValueError(f"{season}: {len(rows)} of {len(teams)} clubs matched to FPL; expected {CLUBS}.")
    stored = store(conn, rows)
    log(f"  [coaches] {season}: {stored} clubs recorded, {sum(r['coach_name'] is None for r in rows)} without a coach")
    return stored


def main() -> None:
    from dotenv import load_dotenv

    from fpl_nexus.config import current_season
    from fpl_nexus.db.connection import get_connection

    load_dotenv(".env")
    key = os.environ.get("FOOTBALL_DATA_API_KEY")
    if not key:
        print("  [coaches] skipped: no FOOTBALL_DATA_API_KEY (free key from football-data.org)")
        return
    with get_connection() as conn:
        ingest(conn, Client(key), current_season())
        conn.commit()


if __name__ == "__main__":
    main()
