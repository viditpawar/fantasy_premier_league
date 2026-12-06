"""Bookmaker odds for Premier League fixtures (FPL Nexus), from football-data.co.uk.

The site's free files carry, for every match, the average pre-closing odds
across bookmakers: home win, draw, away win, and over/under 2.5 goals. It
collects them on Friday afternoon for matches from Friday to Monday, and on
Tuesday afternoon for midweek matches. Closing odds are never used.

Each match is stored with its margin-free probabilities, the Poisson rates
they imply (`models.match.implied_rates`) and an estimated collection time.
The match model uses a match's odds only if that time is no later than its
gameweek's deadline.

Two tables (audit V2):

- `odds_snapshots` is append-only. A row is added whenever a fixture's odds
  differ from its last snapshot, with the original decimal odds, the measured
  download time, the source file's URL and SHA-256, the deadline, and a time
  basis: `observed` when this program downloaded the odds before the deadline,
  `inferred` when only the publisher's schedule says they existed by then.
  Re-reading an unchanged file adds nothing; a revised file never replaces an
  earlier observation.
- `fixture_odds` is the latest view, for the match model and the website.

Strict prospective evaluation uses only `observed` snapshots (`strict_odds`);
historical evaluations with `inferred` times are reconstructions and are
labelled so. Each file also goes through `quality()`.

    python -m fpl_nexus.ingest.odds            # every season since 2022-23, plus the coming fixtures
    python -m fpl_nexus.ingest.odds --current  # this season and the coming fixtures only
"""

from __future__ import annotations

import argparse
import csv
import hashlib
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
MARKET = "1x2+ou2.5"
# Quality limits: bookmaker margins (sum of inverse odds) and plausible goal rates.
MARGIN_1X2 = (1.0, 1.25)
MARGIN_OU = (1.0, 1.2)
GOAL_RATE = (0.2, 4.0)
RESCHEDULE_DAYS = 1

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
        margins = (float(result.sum()), float(goals.sum()))
        result, goals = result / result.sum(), goals / goals.sum()
        match_day = _date(record["Date"])
        rows.append({
            "home_code": CLUBS[home], "away_code": CLUBS[away], "match_date": match_day,
            "collected_at": collected_at(match_day),
            "p_home": float(result[0]), "p_draw": float(result[1]), "p_away": float(result[2]),
            "p_over": float(goals[0]), "odds": tuple(float(v) for v in odds), "margins": margins,
        })
    return rows, incomplete


def fetch(url: str) -> str:
    response = requests.get(url, timeout=30, headers={"User-Agent": "fpl-nexus/0.1"})
    response.raise_for_status()
    return response.content.decode("utf-8-sig", errors="replace")


def time_basis(retrieved_at: datetime, deadline: datetime | None) -> str:
    """'observed' when downloaded before the deadline; otherwise only the schedule estimate vouches for it."""
    return "observed" if deadline is not None and retrieved_at < deadline else "inferred"


def quality(rows: list[dict], matched: list[tuple[int, dict]], fixtures: dict, rates: tuple) -> dict:
    """Problems in one file's rows: counts, and up to five examples each.

    Margins outside the usual range, a fixture listed twice, a date more than
    a day from FPL's kickoff (rescheduled or mismatched), implausible goal
    rates, and goal rates that disagree with the win chances.
    """
    issues: dict[str, list[str]] = {}

    def flag(kind: str, text: str) -> None:
        issues.setdefault(kind, []).append(text)

    seen: set[tuple[int, int]] = set()
    for r in rows:
        pair = (r["home_code"], r["away_code"])
        name = f"{pair[0]}-{pair[1]} {r['match_date']}"
        if pair in seen:
            flag("duplicate_fixture", name)
        seen.add(pair)
        if pair not in fixtures:
            flag("unmatched_fixture", name)
        m1, m2 = r.get("margins", (1.05, 1.05))
        if not MARGIN_1X2[0] <= m1 <= MARGIN_1X2[1] or not MARGIN_OU[0] <= m2 <= MARGIN_OU[1]:
            flag("margin_out_of_range", f"{name} ({m1:.3f}, {m2:.3f})")
        if abs(r["p_home"] + r["p_draw"] + r["p_away"] - 1) > 1e-6:
            flag("probabilities_do_not_sum_to_one", name)
    home, away = rates
    for (fixture, r), h, a in zip(matched, home, away):
        name = f"fixture {fixture}"
        kickoff = fixtures[(r["home_code"], r["away_code"])][1]
        if kickoff is not None and abs((kickoff.date() - r["match_date"]).days) > RESCHEDULE_DAYS:
            flag("date_differs_from_fpl", f"{name}: file {r['match_date']}, FPL {kickoff.date()}")
        if not (np.isfinite(h) and np.isfinite(a)) or not (GOAL_RATE[0] <= h <= GOAL_RATE[1]
                                                            and GOAL_RATE[0] <= a <= GOAL_RATE[1]):
            flag("extreme_goal_rate", f"{name}: {h:.2f}-{a:.2f}")
        elif (r["p_home"] - r["p_away"]) * (h - a) < 0 and abs(r["p_home"] - r["p_away"]) > 0.05:
            flag("inconsistent_markets", f"{name}: win chances {r['p_home']:.2f}/{r['p_away']:.2f}, rates {h:.2f}/{a:.2f}")
    return {kind: {"count": len(found), "examples": found[:5]} for kind, found in issues.items()}


def snapshot_rows(season: str, matched: list[tuple[int, dict]], rates: tuple, fixtures: dict, latest: dict,
                  retrieved_at: datetime, url: str, sha: str) -> list[tuple]:
    """Rows for `odds_snapshots`: only fixtures whose odds differ from their last snapshot."""
    out = []
    for (fixture, r), h, a in zip(matched, *rates):
        if latest.get(fixture) == tuple(round(v, 3) for v in r["odds"]):
            continue
        deadline = fixtures[(r["home_code"], r["away_code"])][2]
        out.append((season, fixture, SOURCE, retrieved_at, MARKET, None, r["collected_at"],
                    time_basis(retrieved_at, deadline), deadline, url, sha, r["match_date"], *r["odds"],
                    round(r["p_home"], 5), round(r["p_draw"], 5), round(r["p_away"], 5), round(r["p_over"], 5),
                    round(float(h), 4), round(float(a), 4)))
    return out


def strict_odds(conn, season: str) -> dict[int, dict]:
    """Per fixture, the last snapshot this program downloaded before the fixture's deadline.

    The deadline is the fixture's gameweek's as it stands now, so a fixture
    moved to another gameweek is judged against its new deadline. These are
    the only odds a strict prospective evaluation may use; fixtures with none
    fall back to the statistical model.
    """
    rows = conn.execute(
        """select distinct on (o.fixture_id) o.fixture_id, o.retrieved_at, o.home_goals, o.away_goals,
                  o.p_home, o.p_draw, o.p_away
           from odds_snapshots o
           join fixtures f on f.season = o.season and f.id = o.fixture_id
           join gameweeks g on g.season = f.season and g.id = f.gameweek
           where o.season = %s and o.source = %s and o.retrieved_at < g.deadline_time
           order by o.fixture_id, o.retrieved_at desc""", (season, SOURCE)).fetchall()
    return {r[0]: {"retrieved_at": r[1], "home_goals": float(r[2]), "away_goals": float(r[3]),
                   "p_home": float(r[4]), "p_draw": float(r[5]), "p_away": float(r[6])} for r in rows}


def store(conn, season: str, rows: list[dict], url: str = "", sha: str = "",
          retrieved_at: datetime | None = None) -> dict:
    """Match rows to the season's fixtures by home and away club; snapshot changes, then upsert the latest.

    Clubs meet once at each ground a season, so the club pair finds a fixture
    even when it was rescheduled to another gameweek.
    """
    from fpl_nexus.models.match import implied_rates

    retrieved_at = retrieved_at or datetime.now(UTC)
    fixtures = {
        (home, away): (fixture, kickoff, deadline)
        for fixture, home, away, kickoff, deadline in conn.execute(
            """
            select f.id, th.code, ta.code, f.kickoff_time, g.deadline_time
            from fixtures f
            join teams th on th.season = f.season and th.id = f.team_h
            join teams ta on ta.season = f.season and ta.id = f.team_a
            left join gameweeks g on g.season = f.season and g.id = f.gameweek
            where f.season = %s
            """,
            (season,),
        ).fetchall()
    }
    matched = [(fixtures[(r["home_code"], r["away_code"])][0], r) for r in rows
               if (r["home_code"], r["away_code"]) in fixtures]
    if not matched:
        return {"season": season, "stored": 0, "snapshots": 0, "unmatched": len(rows),
                "issues": quality(rows, [], fixtures, ([], []))}
    home, away = implied_rates([r["p_home"] for _, r in matched], [r["p_away"] for _, r in matched],
                               [r["p_over"] for _, r in matched])
    latest = {r[0]: tuple(round(float(v), 3) for v in r[1:]) for r in conn.execute(
        """select distinct on (fixture_id) fixture_id, odds_home, odds_draw, odds_away, odds_over, odds_under
           from odds_snapshots where season = %s and source = %s order by fixture_id, retrieved_at desc""",
        (season, SOURCE)).fetchall()}
    snapshots = snapshot_rows(season, matched, (home, away), fixtures, latest, retrieved_at, url, sha)
    if snapshots:
        conn.cursor().executemany(
            """INSERT INTO odds_snapshots (season, fixture_id, source, retrieved_at, market, published_at,
                   estimated_at, time_basis, deadline_time, file_url, file_sha256, match_date, odds_home, odds_draw,
                   odds_away, odds_over, odds_under, p_home, p_draw, p_away, p_over_2_5, home_goals, away_goals)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
               ON CONFLICT DO NOTHING""", snapshots)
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
    issues = quality(rows, matched, fixtures, (home, away))
    return {"season": season, "stored": len(matched), "snapshots": len(snapshots),
            "observed": sum(1 for s in snapshots if s[7] == "observed"),
            "unmatched": len(rows) - len(matched), "issues": issues}


def ingest(conn, seasons: list[str], current: str, log=print) -> list[dict]:
    """Each season's file, then the coming fixtures (this season's) from fixtures.csv."""
    results = []

    def one(season: str, url: str, label: str) -> None:
        text = fetch(url)
        retrieved_at = datetime.now(UTC)
        rows, incomplete = parse(text)
        sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
        result = {**store(conn, season, rows, url, sha, retrieved_at), "incomplete": incomplete, "file": label}
        log(f"  [odds] {label}: {result['stored']} fixtures, {result['snapshots']} new snapshot(s) "
            f"({result['observed']} before their deadline), {result['unmatched']} unmatched, "
            f"{incomplete} without full odds")
        for kind, found in result["issues"].items():
            log(f"  [odds] {label} quality: {found['count']} {kind.replace('_', ' ')}, e.g. {found['examples'][0]}")
        results.append(result)

    for season in seasons:
        one(season, SEASON_URL.format(code=season_code(season)), season)
    one(current, FIXTURES_URL, "coming fixtures")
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
