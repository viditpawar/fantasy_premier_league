"""Bookmaker odds for Premier League fixtures (FPL Nexus), from football-data.co.uk.

The site's free files carry, for every match, the average pre-closing odds
across bookmakers: home win, draw, away win, and over/under 2.5 goals. It
collects them on Friday afternoon for matches from Friday to Monday, and on
Tuesday afternoon for midweek matches. Closing odds are never used.

The append-only odds ledger records the measured download and fixture
schedule. The mutable fixture_odds table is a display cache. Strict forecasts
use only observed snapshots, while archive timing is an explicit reconstruction.

    python -m fpl_nexus.ingest.odds            # every season since 2022-23, plus the coming fixtures
    python -m fpl_nexus.ingest.odds --current  # this season and the coming fixtures only
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
from collections import Counter
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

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
UK = ZoneInfo("Europe/London")
STRICT, RECONSTRUCTED, CONSERVATIVE, NONE = "strict", "reconstructed", "conservative", "none"
TIMINGS = (STRICT, RECONSTRUCTED, CONSERVATIVE, NONE)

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
    return number if np.isfinite(number) and number > 1 else None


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
        source_time = (record.get("Time") or "").strip()
        try:
            source_kickoff = datetime.combine(match_day, time.fromisoformat(source_time), tzinfo=UK) if source_time else None
        except ValueError:
            incomplete += 1
            continue
        rows.append({
            "home_code": CLUBS[home], "away_code": CLUBS[away], "match_date": match_day,
            "source_kickoff": source_kickoff,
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


def market_issue(row: dict) -> str | None:
    prices = row["odds"]
    if len(prices) != 5 or any(_odds(price) is None for price in prices):
        return "invalid_odds"
    m1, m2 = sum(1 / p for p in prices[:3]), sum(1 / p for p in prices[3:])
    if not MARGIN_1X2[0] <= m1 <= MARGIN_1X2[1] or not MARGIN_OU[0] <= m2 <= MARGIN_OU[1]:
        return "margin_out_of_range"
    probabilities = (row["p_home"], row["p_draw"], row["p_away"], row["p_over"])
    if not all(np.isfinite(p) and 0 < p < 1 for p in probabilities):
        return "invalid_probability"
    expected = [*(1 / p / m1 for p in prices[:3]), 1 / prices[3] / m2]
    if not np.allclose(probabilities, expected, atol=0.00002, rtol=0):
        return "probabilities_disagree_with_odds"
    return None


def rate_issue(row: dict, home: float, away: float) -> str | None:
    if not all(np.isfinite(rate) and GOAL_RATE[0] <= rate <= GOAL_RATE[1] for rate in (home, away)):
        return "extreme_goal_rate"
    win_gap = row["p_home"] - row["p_away"]
    if abs(win_gap) > 0.05 and win_gap * (home - away) < 0:
        return "inconsistent_markets"
    return None


def date_matches(kickoff: datetime | None, match_date: date) -> bool:
    return kickoff is not None and kickoff.astimezone(UK).date() == match_date


def audit(rows: list[dict], matched: list[tuple[int, dict]], fixtures: dict, rates: tuple) -> tuple[dict, set]:
    """Identify rows disqualified from both the archive and the display copy."""
    issues: dict[str, list[str]] = {}
    rejected = set()

    def flag(pair, kind, example):
        issues.setdefault(kind, []).append(example)
        rejected.add(pair)

    counts = Counter((r["home_code"], r["away_code"]) for r in rows)
    for pair, count in counts.items():
        for _ in range(count - 1):
            flag(pair, "duplicate_fixture", str(pair))
    for row in rows:
        pair = row["home_code"], row["away_code"]
        name = f"{pair[0]}-{pair[1]} {row['match_date']}"
        if pair not in fixtures:
            flag(pair, "unmatched_fixture", name)
        elif not date_matches(fixtures[pair][1], row["match_date"]):
            flag(pair, "date_differs_from_fpl", name)
        elif row.get("source_kickoff") and row["source_kickoff"] != fixtures[pair][1]:
            flag(pair, "kickoff_differs_from_fpl", name)
        if issue := market_issue(row):
            flag(pair, issue, name)
    for (fixture, row), home, away in zip(matched, *rates):
        if issue := rate_issue(row, home, away):
            flag((row["home_code"], row["away_code"]), issue, f"fixture {fixture}: {home:.2f}-{away:.2f}")
    return {kind: {"count": len(found), "examples": found[:5]} for kind, found in issues.items()}, rejected


def quality(rows: list[dict], matched: list[tuple[int, dict]], fixtures: dict, rates: tuple) -> dict:
    return audit(rows, matched, fixtures, rates)[0]


def snapshot_rows(season: str, matched: list[tuple[int, dict]], rates: tuple, fixtures: dict, latest: dict,
                  retrieved_at: datetime, url: str, sha: str, source: str = SOURCE) -> list[tuple]:
    """Keep live observations and deduplicate repeated archive readings."""
    out = []
    for (fixture, row), home, away in zip(matched, *rates):
        _, kickoff, deadline, gameweek = fixtures[(row["home_code"], row["away_code"])]
        basis = time_basis(retrieved_at, deadline) if row.get("source_kickoff") else "inferred"
        if basis == "inferred" and latest.get(fixture) == (row["odds"], row["match_date"], gameweek, kickoff, deadline):
            continue
        out.append((season, fixture, source, retrieved_at, MARKET, row.get("published_at"), row["collected_at"],
                    basis, deadline, url, sha, row["match_date"], *row["odds"],
                    round(row["p_home"], 5), round(row["p_draw"], 5), round(row["p_away"], 5),
                    round(row["p_over"], 5), round(float(home), 4), round(float(away), 4), gameweek, kickoff,
                    row.get("source_kickoff")))
    return out


def selected_odds(conn, timing: str, cutoff: datetime, season: str | None = None) -> dict[tuple[str, int], dict]:
    """Select observations for the fixture schedule being forecast.

    An observation tied to a past schedule stays in the ledger. It cannot
    become eligible merely because a later schedule moved the deadline.
    """
    if timing not in TIMINGS:
        raise ValueError(f"unknown odds timing {timing!r}")
    if timing == NONE:
        return {}
    where = ["o.source = %s", "o.market = %s"]
    params = [SOURCE, MARKET]
    if season is not None:
        where.append("o.season = %s")
        params.append(season)
    if timing == STRICT:
        where.append("""o.time_basis = 'observed' and o.retrieved_at < %s and o.recorded_at < %s
                        and o.retrieved_at < o.deadline_time and o.recorded_at < o.deadline_time
                        and o.retrieved_at < o.kickoff_time and o.fixture_gameweek = f.gameweek
                        and o.kickoff_time = f.kickoff_time and o.source_kickoff_time = f.kickoff_time
                        and o.deadline_time = g.deadline_time
                        and o.file_url <> '' and o.file_sha256 <> ''""")
        params.extend((cutoff, cutoff))
    else:
        where.append("""o.estimated_at is not null and (o.fixture_gameweek is null or
                        (o.fixture_gameweek = f.gameweek and o.kickoff_time = f.kickoff_time
                         and o.deadline_time is not distinct from g.deadline_time))""")
    rows = conn.execute(
        """select o.season, o.fixture_id, o.snapshot_id, o.retrieved_at, o.estimated_at,
                  o.deadline_time, o.match_date, o.odds_home, o.odds_draw, o.odds_away, o.odds_over, o.odds_under,
                  o.p_home, o.p_draw, o.p_away, o.p_over_2_5, o.home_goals, o.away_goals, f.kickoff_time, f.gameweek
           from odds_snapshots o
           join fixtures f on f.season = o.season and f.id = o.fixture_id
           left join gameweeks g on g.season = f.season and g.id = f.gameweek
           where """ + " and ".join(where) + " order by o.season, o.fixture_id, o.retrieved_at desc",
        params).fetchall()
    selected = {}
    delay = timedelta(days=1 if timing == CONSERVATIVE else 0)
    for s, fixture, snapshot, retrieved, estimate, deadline, day, *values in rows:
        key = (s, fixture)
        kickoff, gameweek = values[-2:]
        if key in selected or not date_matches(kickoff, day):
            continue
        home_goals, away_goals = map(float, values[9:11])
        market = dict(zip(("p_home", "p_draw", "p_away", "p_over"), map(float, values[5:9])))
        market["odds"] = tuple(map(float, values[:5]))
        if market_issue(market) or rate_issue(market, home_goals, away_goals):
            continue
        selected[key] = {**market, "id": snapshot, "retrieved_at": retrieved, "deadline": deadline,
                         "gameweek": gameweek, "kickoff": kickoff, "home_goals": home_goals, "away_goals": away_goals,
                         "available_at": retrieved if timing == STRICT else estimate + delay}
    return selected


def strict_odds(conn, season: str, cutoff: datetime | None = None) -> dict[int, dict]:
    return {fixture: record for (_, fixture), record in
            selected_odds(conn, STRICT, cutoff or datetime.now(UTC), season).items()}


def store(conn, season: str, rows: list[dict], url: str = "", sha: str = "",
          retrieved_at: datetime | None = None, *, source: str = SOURCE, target_gameweek: int | None = None) -> dict:
    """Match by club pair and UK kickoff date, then store accepted observations."""
    from fpl_nexus.models.match import implied_rates

    retrieved_at = retrieved_at or datetime.now(UTC)
    candidates = conn.execute(
            """
            select f.id, th.code, ta.code, f.kickoff_time, g.deadline_time, f.gameweek
            from fixtures f
            join teams th on th.season = f.season and th.id = f.team_h
            join teams ta on ta.season = f.season and ta.id = f.team_a
            left join gameweeks g on g.season = f.season and g.id = f.gameweek
            where f.season = %s
            """,
            (season,),
        ).fetchall()
    pair_counts = Counter((home, away) for _, home, away, *_ in candidates)
    fixtures = {(home, away): (fixture, kickoff, deadline, gameweek)
                for fixture, home, away, kickoff, deadline, gameweek in candidates if pair_counts[(home, away)] == 1}
    if target_gameweek is not None:
        fixtures = {pair: item for pair, item in fixtures.items() if item[3] == target_gameweek}
        rows = [row for row in rows if (row["home_code"], row["away_code"]) in fixtures]
    matched = [(fixtures[(r["home_code"], r["away_code"])][0], r) for r in rows
               if (r["home_code"], r["away_code"]) in fixtures]
    valid = [(fixture, row) for fixture, row in matched if market_issue(row) is None]
    home, away = implied_rates([r["p_home"] for _, r in valid], [r["p_away"] for _, r in valid],
                               [r["p_over"] for _, r in valid]) if valid else ([], [])
    issues, rejected = audit(rows, valid, fixtures, (home, away))
    accepted = [((fixture, row), h, a) for (fixture, row), h, a in zip(valid, home, away)
                if (row["home_code"], row["away_code"]) not in rejected]
    matched, home, away = map(list, zip(*accepted)) if accepted else ([], [], [])
    latest = {r[0]: (tuple(map(float, r[1:6])), *r[6:]) for r in conn.execute(
        """select distinct on (fixture_id) fixture_id, odds_home, odds_draw, odds_away, odds_over, odds_under,
                  match_date, fixture_gameweek, kickoff_time, deadline_time
           from odds_snapshots where season = %s and source = %s and time_basis = 'inferred'
           order by fixture_id, retrieved_at desc""",
        (season, source)).fetchall()}
    snapshots = snapshot_rows(season, matched, (home, away), fixtures, latest, retrieved_at, url, sha, source)
    if target_gameweek is not None:
        snapshots = [row for row in snapshots if row[7] == "observed"]
        eligible = {row[1] for row in snapshots}
        retained = [(pair, h, a) for pair, h, a in zip(matched, home, away) if pair[0] in eligible]
        matched, home, away = map(list, zip(*retained)) if retained else ([], [], [])
    if snapshots:
        conn.cursor().executemany(
            """INSERT INTO odds_snapshots (season, fixture_id, source, retrieved_at, market, published_at,
                   estimated_at, time_basis, deadline_time, file_url, file_sha256, match_date, odds_home, odds_draw,
                   odds_away, odds_over, odds_under, p_home, p_draw, p_away, p_over_2_5, home_goals, away_goals,
                   fixture_gameweek, kickoff_time, source_kickoff_time)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                       %s, %s, %s)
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
        [(season, fixture, source, r["match_date"], r["collected_at"], round(r["p_home"], 5),
          round(r["p_draw"], 5), round(r["p_away"], 5), round(r["p_over"], 5),
          round(float(h), 4), round(float(a), 4))
         for (fixture, r), h, a in zip(matched, home, away)],
    )
    return {"season": season, "stored": len(matched), "snapshots": len(snapshots),
            "observed": sum(1 for s in snapshots if s[7] == "observed"),
            "unmatched": issues.get("unmatched_fixture", {}).get("count", 0),
            "rejected": len(rows) - len(matched), "issues": issues}


def ingest(conn, seasons: list[str], current: str, log=print) -> list[dict]:
    """Each season's file, then the coming fixtures (this season's) from fixtures.csv."""
    results = []

    def one(season: str, url: str, label: str) -> None:
        text = fetch(url)
        retrieved_at = datetime.now(UTC)
        rows, incomplete = parse(text)
        sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
        result = {**store(conn, season, rows, url, sha, retrieved_at), "incomplete": incomplete, "file": label,
                  "listed": [(row["home_code"], row["away_code"]) for row in rows]}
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


def coverage_status(listed: int, incomplete: int, observed: int, fixtures: int, hours_left: float) -> tuple[str, str]:
    """Classify the open gameweek's strict odds: (level, message), level ok/notice/warning/error.

    Published but not stored as a deadline-eligible observation is a collection
    failure (error). Not yet published is the source's timing: a notice, or a
    warning in the last 24 hours, when the forecast will use the statistical
    fallback for the missing fixtures.
    """
    if fixtures and observed >= fixtures:
        return "ok", f"{observed}/{fixtures} fixtures have deadline-eligible odds."
    if listed > observed:
        return "error", (f"The source lists {listed} of {fixtures} fixtures with full odds but only {observed} are "
                         "stored as deadline-eligible observations: a collection or matching failure.")
    if incomplete:
        return "warning", f"The source lists {incomplete} fixture(s) without full odds; {observed}/{fixtures} usable."
    level = "warning" if hours_left <= 24 else "notice"
    return level, (f"The source has not published odds for {fixtures - observed} of {fixtures} fixtures yet "
                   f"({hours_left:.0f} h to the deadline); missing fixtures use the statistical fallback.")


def report_coverage(conn, season: str, coming: dict, now: datetime) -> int:
    """Print the open gameweek's odds coverage as a GitHub annotation; 1 on a collection failure."""
    open_week = conn.execute(
        "select id, deadline_time from gameweeks where season = %s and deadline_time > %s order by deadline_time limit 1",
        (season, now)).fetchone()
    if open_week is None:
        print("No open gameweek.")
        return 0
    week, deadline = open_week
    pairs = {(home, away) for home, away in conn.execute(
        """select th.code, ta.code from fixtures f
           join teams th on th.season = f.season and th.id = f.team_h
           join teams ta on ta.season = f.season and ta.id = f.team_a
           where f.season = %s and f.gameweek = %s""", (season, week)).fetchall()}
    listed = len(pairs & set(coming.get("listed", [])))
    observed = sum(1 for record in strict_odds(conn, season, now).values() if record.get("gameweek") == week)
    level, message = coverage_status(listed, coming.get("incomplete", 0), observed, len(pairs),
                                     (deadline - now).total_seconds() / 3600)
    prefix = {"ok": "", "notice": "::notice::", "warning": "::warning::", "error": "::error::"}[level]
    print(f"{prefix}GW{week} odds: {message}")
    return 1 if level == "error" else 0


def main() -> None:
    from fpl_nexus.config import current_season
    from fpl_nexus.db.connection import get_connection

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--current", action="store_true", help="this season and the coming fixtures only")
    parser.add_argument("--alert", action="store_true",
                        help="report the open gameweek's odds coverage; exit 1 if published odds were not stored")
    args = parser.parse_args()
    season = current_season()
    with get_connection() as conn:
        known = [s for (s,) in conn.execute(
            "select distinct season from fixtures where season >= %s order by season", (FIRST_SEASON,)
        ).fetchall()]
        results = ingest(conn, [season] if args.current else known, season)
        conn.commit()
        if args.alert:
            raise SystemExit(report_coverage(conn, season, results[-1], datetime.now(UTC)))


if __name__ == "__main__":
    main()
