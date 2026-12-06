"""Champions League matches of Premier League clubs (FPL Nexus, D4), from football-data.org.

The free tier serves the Premier League and the Champions League from 2023-24
on (an API key in `.env` as FOOTBALL_DATA_API_KEY; free registration). The
Europa League, the Conference League and the domestic cups are not included.

Clubs are matched to FPL's stable club codes through each season's Premier
League matches: a kickoff with one match on both sides pairs two clubs, and
known clubs then resolve the shared kickoffs, until all twenty are matched.
Requests follow the API's throttling headers (10 a minute on the free tier).

    python -m fpl_nexus.ingest.calendar            # every season since 2023-24
    python -m fpl_nexus.ingest.calendar --current  # this season only
"""

from __future__ import annotations

import argparse
import os
import time
from collections import defaultdict
from datetime import UTC, datetime

import requests

API = "https://api.football-data.org/v4"
FIRST_SEASON = "2023-24"
SOURCE = "football-data.org"
MAX_RETRIES = 3


def season_year(season: str) -> int:
    """'2025-26' -> 2025, the API's season parameter."""
    return int(season[:4])


def kickoff_key(moment) -> str:
    """A kickoff to the minute, in UTC, from an API string or a datetime."""
    if isinstance(moment, str):
        moment = datetime.fromisoformat(moment)
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M")


class Client:
    """GET with the key, waiting when the minute's allowance runs out."""

    def __init__(self, key: str, session=None, sleep=time.sleep, log=print):
        self.key, self.session, self.sleep, self.log = key, session or requests.Session(), sleep, log

    def get(self, path: str) -> dict:
        for _ in range(MAX_RETRIES + 1):
            response = self.session.get(API + path, timeout=30,
                                        headers={"X-Auth-Token": self.key, "User-Agent": "fpl-nexus/0.1"})
            reset = int(response.headers.get("X-RequestCounter-Reset", "60") or 60)
            if response.status_code == 429:
                self.log(f"  [calendar] rate limited; waiting {reset + 1}s")
                self.sleep(reset + 1)
                continue
            response.raise_for_status()
            available = response.headers.get("X-Requests-Available-Minute")
            if available is not None and int(available) <= 1:
                self.sleep(reset + 1)
            return response.json()
        raise RuntimeError(f"football-data.org kept refusing {path} (rate limit)")


def club_map(api_matches: list[dict], fixtures: list[tuple]) -> tuple[dict[int, int], int]:
    """API team id -> FPL club code, from one season's Premier League matches.

    `fixtures` holds (kickoff, home_code, away_code) from FPL. Returns the map and
    how many API matches, once mapped, have no identical FPL fixture at their
    kickoff (rescheduled times); more than 5% means the matching failed.
    """
    fpl = defaultdict(list)
    for kickoff, home, away in fixtures:
        if kickoff is not None:
            fpl[kickoff_key(kickoff)].append((home, away))
    api = defaultdict(list)
    for m in api_matches:
        if m.get("utcDate") and m["homeTeam"].get("id") and m["awayTeam"].get("id"):
            api[kickoff_key(m["utcDate"])].append((m["homeTeam"]["id"], m["awayTeam"]["id"]))
    mapping: dict[int, int] = {}
    changed = True
    while changed:
        changed = False
        for key, pairs in api.items():
            candidates = fpl.get(key, [])
            for home_id, away_id in pairs:
                options = candidates
                if home_id in mapping:
                    options = [c for c in options if c[0] == mapping[home_id]]
                if away_id in mapping:
                    options = [c for c in options if c[1] == mapping[away_id]]
                taken = set(mapping.values())
                options = [c for c in options
                           if (home_id in mapping or c[0] not in taken) and (away_id in mapping or c[1] not in taken)]
                if len(options) == 1:
                    home, away = options[0]
                    for team, code in ((home_id, home), (away_id, away)):
                        if team not in mapping:
                            mapping[team] = code
                            changed = True
    if len(set(mapping.values())) != len(mapping):
        raise ValueError("Two API clubs matched the same FPL club.")
    total = sum(len(pairs) for pairs in api.values())
    differ = sum(1 for key, pairs in api.items() for home_id, away_id in pairs
                 if (mapping.get(home_id), mapping.get(away_id)) not in fpl.get(key, []))
    if total and differ > 0.05 * total:
        raise ValueError(f"Club matching failed: {differ} of {total} matches disagree with FPL's fixtures.")
    return mapping, differ


def europe_rows(matches: list[dict], mapping: dict[int, int], season: str, competition: str) -> list[dict]:
    """The matches with at least one Premier League club, ready to store."""
    rows = []
    for m in matches:
        home, away = m["homeTeam"], m["awayTeam"]
        home_code, away_code = mapping.get(home.get("id")), mapping.get(away.get("id"))
        if (home_code is None and away_code is None) or not m.get("utcDate"):
            continue
        rows.append({
            "source_id": int(m["id"]), "competition": competition, "season": season,
            "kickoff": datetime.fromisoformat(m["utcDate"]),
            "status": m.get("status") or "", "stage": m.get("stage"),
            "home_code": home_code, "away_code": away_code,
            "home_name": home.get("name") or "TBD", "away_name": away.get("name") or "TBD",
        })
    return rows


def store(conn, rows: list[dict]) -> int:
    if rows:
        conn.cursor().executemany(
            """
            INSERT INTO club_matches (source_id, competition, season, kickoff, status, stage,
                home_code, away_code, home_name, away_name, fetched_at)
            VALUES (%(source_id)s, %(competition)s, %(season)s, %(kickoff)s, %(status)s, %(stage)s,
                %(home_code)s, %(away_code)s, %(home_name)s, %(away_name)s, now())
            ON CONFLICT (source_id) DO UPDATE SET
                kickoff = EXCLUDED.kickoff, status = EXCLUDED.status, stage = EXCLUDED.stage,
                home_code = EXCLUDED.home_code, away_code = EXCLUDED.away_code,
                home_name = EXCLUDED.home_name, away_name = EXCLUDED.away_name, fetched_at = EXCLUDED.fetched_at
            """,
            rows,
        )
    return len(rows)


def fpl_fixtures(conn, season: str) -> list[tuple]:
    return conn.execute(
        """
        select f.kickoff_time, th.code, ta.code
        from fixtures f
        join teams th on th.season = f.season and th.id = f.team_h
        join teams ta on ta.season = f.season and ta.id = f.team_a
        where f.season = %s
        """,
        (season,),
    ).fetchall()


def ingest(conn, client: Client, seasons: list[str], log=print) -> list[dict]:
    results = []
    for season in seasons:
        year = season_year(season)
        league = client.get(f"/competitions/PL/matches?season={year}")["matches"]
        mapping, unmatched = club_map(league, fpl_fixtures(conn, season))
        clubs = {m["homeTeam"]["id"] for m in league if m["homeTeam"].get("id")}
        if clubs - set(mapping):
            raise ValueError(f"{season}: {len(clubs - set(mapping))} Premier League club(s) not matched to FPL")
        europe = client.get(f"/competitions/CL/matches?season={year}")["matches"]
        stored = store(conn, europe_rows(europe, mapping, season, "CL"))
        result = {"season": season, "clubs": len(mapping), "pl_unmatched": unmatched, "cl_matches": stored}
        log(f"  [calendar] {season}: {len(mapping)} clubs matched ({unmatched} PL kickoffs differ), "
            f"{stored} Champions League matches")
        results.append(result)
    return results


def main() -> None:
    from dotenv import load_dotenv

    from fpl_nexus.config import current_season
    from fpl_nexus.db.connection import get_connection

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--current", action="store_true", help="this season only")
    args = parser.parse_args()
    load_dotenv(".env")
    key = os.environ.get("FOOTBALL_DATA_API_KEY")
    if not key:
        print("  [calendar] skipped: no FOOTBALL_DATA_API_KEY (free key from football-data.org)")
        return
    season = current_season()
    with get_connection() as conn:
        seasons = [season] if args.current else [s for (s,) in conn.execute(
            "select distinct season from fixtures where season >= %s order by season", (FIRST_SEASON,)).fetchall()]
        ingest(conn, Client(key), seasons)
        conn.commit()


if __name__ == "__main__":
    main()
