"""Bookmaker odds for Premier League fixtures (FPL Nexus), from football-data.co.uk.

The site's free files carry, for every match, the average pre-closing odds
across bookmakers: home win, draw, away win, and over/under 2.5 goals. It
collects them on Friday afternoon for matches from Friday to Monday, and on
Tuesday afternoon for midweek matches. Closing odds are never used.

Each match is stored with its margin-free probabilities, the Poisson rates
they imply (`models.match.implied_rates`) and an estimated collection time.
The match model uses a match's odds only if that time is no later than its
gameweek's deadline.

    python -m fpl_nexus.ingest.odds            # every season since 2022-23, plus the coming fixtures
    python -m fpl_nexus.ingest.odds --current  # this season and the coming fixtures only
"""

from __future__ import annotations

import argparse
import csv
import io
from datetime import UTC, date, datetime, time, timedelta

import numpy as np
import requests

SEASON_URL = "https://www.football-data.co.uk/mmz4281/{code}/E0.csv"
FIXTURES_URL = "https://www.football-data.co.uk/fixtures.csv"
SOURCE = "football-data"
FIRST_SEASON = "2022-23"
# The collection is "Friday afternoon" or "Tuesday afternoon" (UK); this is its assumed time.
COLLECTION_HOUR_UTC = 16
ODDS_COLUMNS = ("AvgH", "AvgD", "AvgA", "Avg>2.5", "Avg<2.5")

# football-data's club names, by FPL's stable club code.
CLUBS = {
    "Arsenal": 3, "Aston Villa": 7, "Bournemouth": 91, "Brentford": 94, "Brighton": 36, "Burnley": 90,
    "Chelsea": 8, "Coventry": 9, "Crystal Palace": 31, "Everton": 11, "Fulham": 54, "Hull": 88,
    "Ipswich": 40, "Leeds": 2, "Leicester": 13, "Liverpool": 14, "Luton": 102, "Man City": 43,
    "Man United": 1, "Newcastle": 4, "Nott'm Forest": 17, "Sheffield United": 49, "Southampton": 20,
    "Sunderland": 56, "Tottenham": 6, "West Ham": 21, "Wolves": 39,
}


def season_code(season: str) -> str:
    """'2025-26' -> '2526', the site's folder name."""
    return season[2:4] + season[5:7]


def collected_at(match_day: date) -> datetime:
    """When the site collected a match's pre-closing odds (an estimate).

    Friday afternoon for Friday to Monday matches; Tuesday afternoon for
    Tuesday to Thursday matches.
    """
    days_back = {4: 0, 5: 1, 6: 2, 0: 3, 1: 0, 2: 1, 3: 2}[match_day.weekday()]
    return datetime.combine(match_day - timedelta(days=days_back), time(COLLECTION_HOUR_UTC), tzinfo=UTC)


def _date(text: str) -> date:
    for layout in ("%d/%m/%Y", "%d/%m/%y"):
        try:
            return datetime.strptime(text.strip(), layout).replace(tzinfo=UTC).date()
        except ValueError:
            continue
    raise ValueError(f"Unrecognised date {text!r}")


def _odds(value: str) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number > 1 else None


def parse(text: str) -> tuple[list[dict], int]:
    """Premier League rows with complete odds, and how many rows lacked them.

    Margin-free probabilities come from normalising each market's inverse odds.
    An unknown club name raises, so a newly promoted club is never dropped silently.
    """
    rows, incomplete = [], 0
    for record in csv.DictReader(io.StringIO(text.lstrip("﻿"))):
        if record.get("Div", "E0") != "E0" or not record.get("HomeTeam"):
            continue
        home, away = record["HomeTeam"].strip(), record["AwayTeam"].strip()
        for club in (home, away):
            if club not in CLUBS:
                raise ValueError(f"Unknown club {club!r}: add it to ingest.odds.CLUBS")
        odds = [_odds(record.get(column)) for column in ODDS_COLUMNS]
        if any(value is None for value in odds):
            incomplete += 1
            continue
        result = 1 / np.array(odds[:3])
        goals = 1 / np.array(odds[3:])
        result, goals = result / result.sum(), goals / goals.sum()
        match_day = _date(record["Date"])
        rows.append({
            "home_code": CLUBS[home], "away_code": CLUBS[away], "match_date": match_day,
            "collected_at": collected_at(match_day),
            "p_home": float(result[0]), "p_draw": float(result[1]), "p_away": float(result[2]),
            "p_over": float(goals[0]),
        })
    return rows, incomplete


def fetch(url: str) -> str:
    response = requests.get(url, timeout=30, headers={"User-Agent": "fpl-nexus/0.1"})
    response.raise_for_status()
    return response.content.decode("utf-8-sig", errors="replace")


def store(conn, season: str, rows: list[dict]) -> dict:
    """Match rows to the season's fixtures by home and away club, then upsert them."""
    from fpl_nexus.models.match import implied_rates

    fixtures = {
        (home, away): fixture
        for fixture, home, away in conn.execute(
            """
            select f.id, th.code, ta.code
            from fixtures f
            join teams th on th.season = f.season and th.id = f.team_h
            join teams ta on ta.season = f.season and ta.id = f.team_a
            where f.season = %s
            """,
            (season,),
        ).fetchall()
    }
    matched = [(fixtures[(r["home_code"], r["away_code"])], r) for r in rows
               if (r["home_code"], r["away_code"]) in fixtures]
    if not matched:
        return {"season": season, "stored": 0, "unmatched": len(rows)}
    home, away = implied_rates([r["p_home"] for _, r in matched], [r["p_away"] for _, r in matched],
                               [r["p_over"] for _, r in matched])
    conn.cursor().executemany(
        """
        INSERT INTO fixture_odds (season, fixture_id, source, match_date, collected_at,
            p_home, p_draw, p_away, p_over_2_5, home_goals, away_goals, fetched_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, now())
        ON CONFLICT (season, fixture_id, source) DO UPDATE SET
            match_date = EXCLUDED.match_date,
            collected_at = EXCLUDED.collected_at,
            p_home = EXCLUDED.p_home,
            p_draw = EXCLUDED.p_draw,
            p_away = EXCLUDED.p_away,
            p_over_2_5 = EXCLUDED.p_over_2_5,
            home_goals = EXCLUDED.home_goals,
            away_goals = EXCLUDED.away_goals,
            fetched_at = EXCLUDED.fetched_at
        """,
        [(season, fixture, SOURCE, r["match_date"], r["collected_at"], round(r["p_home"], 5),
          round(r["p_draw"], 5), round(r["p_away"], 5), round(r["p_over"], 5),
          round(float(h), 4), round(float(a), 4))
         for (fixture, r), h, a in zip(matched, home, away)],
    )
    return {"season": season, "stored": len(matched), "unmatched": len(rows) - len(matched)}


def ingest(conn, seasons: list[str], current: str, log=print) -> list[dict]:
    """Each season's file, then the coming fixtures (this season's) from fixtures.csv."""
    results = []
    for season in seasons:
        rows, incomplete = parse(fetch(SEASON_URL.format(code=season_code(season))))
        result = {**store(conn, season, rows), "incomplete": incomplete}
        log(f"  [odds] {season}: {result['stored']} fixtures, {result['unmatched']} unmatched, "
            f"{incomplete} without full odds")
        results.append(result)
    rows, incomplete = parse(fetch(FIXTURES_URL))
    result = {**store(conn, current, rows), "incomplete": incomplete, "file": "fixtures"}
    log(f"  [odds] coming fixtures: {result['stored']} stored, {result['unmatched']} unmatched")
    results.append(result)
    return results


def main() -> None:
    from fpl_nexus.config import current_season
    from fpl_nexus.db.connection import get_connection

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--current", action="store_true", help="this season and the coming fixtures only")
    args = parser.parse_args()
    season = current_season()
    with get_connection() as conn:
        known = [s for (s,) in conn.execute(
            "select distinct season from fixtures where season >= %s order by season", (FIRST_SEASON,)
        ).fetchall()]
        ingest(conn, [season] if args.current else known, season)
        conn.commit()


if __name__ == "__main__":
    main()
