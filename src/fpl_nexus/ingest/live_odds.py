"""Timestamped Premier League match odds from The Odds API, stored as their own source.

The champion's match model reads only football-data odds (`odds.selected_odds`);
these observations are recorded beside them (source `the-odds-api`) so the two
can be compared on the same fixtures before any model uses them.

Cost: one call for UK and EU books with the 1X2 and goals markets uses four
credits of the free 500 a month. `--if-due` spends them only in the 30 hours
before a deadline, at most once per `--min-hours`, so a gameweek costs about
eight calls. Each market's price is the median across the books quoting it
(the goals market is the 2.5 line), timestamped no later than the read.
"""

import argparse
import hashlib
import os
from collections import Counter
from datetime import UTC, datetime, timedelta
from statistics import median

import requests

from fpl_nexus.evaluate.ledger import open_deadline
from fpl_nexus.ingest import odds

SOURCE = "the-odds-api"
URL = "https://api.the-odds-api.com/v4/sports/soccer_epl/odds"
REGIONS, MARKETS = "uk,eu", "h2h,totals"
DUE_BEFORE = timedelta(hours=30)
CLUBS = {
    **odds.CLUBS, "AFC Bournemouth": 91, "Brighton and Hove Albion": 36, "Brighton & Hove Albion": 36,
    "Coventry City": 9, "Hull City": 88, "Ipswich Town": 40, "Leicester City": 13, "Luton Town": 102,
    "Leeds United": 2, "Manchester City": 43, "Manchester United": 1,
    "Newcastle United": 4, "Nottingham Forest": 17, "Sunderland AFC": 56, "Tottenham Hotspur": 6,
    "West Ham United": 21, "Wolverhampton Wanderers": 39,
}


def timestamp(value) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed.utcoffset() is not None else None


def quotes(event: dict, observed: datetime) -> tuple[dict, dict, list[datetime]]:
    """Each book's 1X2 and over/under 2.5 prices, from markets updated no later than `observed`."""
    home, away = event.get("home_team"), event.get("away_team")
    result, goals, stamps = {}, {}, []
    for book in event.get("bookmakers", []):
        for market in book.get("markets", []):
            updated = timestamp(market.get("last_update") or book.get("last_update"))
            if not updated or updated > observed:
                continue
            if market.get("key") == "h2h":
                named = {r.get("name"): odds._odds(r.get("price")) for r in market.get("outcomes", [])}
                line = [named.get(home), named.get("Draw"), named.get(away)]
                if all(line):
                    result[book.get("key")] = line
                    stamps.append(updated)
            elif market.get("key") == "totals":
                named = {r.get("name"): odds._odds(r.get("price")) for r in market.get("outcomes", [])
                         if r.get("point") == 2.5}
                line = [named.get("Over"), named.get("Under")]
                if all(line):
                    goals[book.get("key")] = line
                    stamps.append(updated)
    return result, goals, stamps


def parse(events: list[dict], observed: datetime) -> tuple[list[dict], Counter]:
    rows, issues = [], Counter()
    for event in events:
        home, away = event.get("home_team"), event.get("away_team")
        kickoff = timestamp(event.get("commence_time"))
        if home not in CLUBS or away not in CLUBS:
            issues["unknown_club"] += 1
            continue
        if not kickoff or kickoff <= observed:
            issues["started_or_missing_kickoff"] += 1
            continue
        result, goals, stamps = quotes(event, observed)
        if not result or not goals:
            issues["missing_market"] += 1
            continue
        line = tuple(median(column) for column in zip(*result.values())) + tuple(
            median(column) for column in zip(*goals.values()))
        h, d, a, over, under = (1 / price for price in line)
        total, ou = h + d + a, over + under
        rows.append({"home_code": CLUBS[home], "away_code": CLUBS[away], "source_kickoff": kickoff,
                     "match_date": kickoff.astimezone(odds.UK).date(), "collected_at": observed,
                     "published_at": max(stamps), "odds": line, "p_home": h / total, "p_draw": d / total,
                     "p_away": a / total, "p_over": over / ou, "books": (len(result), len(goals))})
    return rows, issues


def due(conn, season: str, now: datetime, min_hours: float) -> str | None:
    """Why no call is due now, or None when one is."""
    target = open_deadline(conn, season)
    if not target:
        return "no open gameweek"
    week, deadline = target
    if not deadline - DUE_BEFORE <= now < deadline:
        return f"GW{week} deadline is not within {DUE_BEFORE.total_seconds() / 3600:.0f} hours"
    last = conn.execute(
        "select max(retrieved_at) from odds_snapshots where season = %s and source = %s and fixture_gameweek = %s",
        (season, SOURCE, week)).fetchone()[0]
    if last and now - last < timedelta(hours=min_hours):
        return f"GW{week} was read {(now - last).total_seconds() / 3600:.1f} hours ago"
    return None


def ingest(conn, season: str, key: str) -> dict:
    target = open_deadline(conn, season)
    if not target:
        return {"reason": "no open gameweek"}
    week, deadline = target
    try:
        response = requests.get(URL, params={"apiKey": key, "regions": REGIONS, "markets": MARKETS,
                                             "oddsFormat": "decimal"}, timeout=25)
        response.raise_for_status()
        observed = datetime.now(UTC)
        events = response.json()
    except (requests.RequestException, ValueError) as exc:
        reply = getattr(exc, "response", None)
        reason = f"HTTP {reply.status_code}" if reply is not None else type(exc).__name__
        raise RuntimeError(f"The Odds API request failed ({reason}).") from None
    if not isinstance(events, list):
        raise TypeError("The Odds API feed did not return a fixture list.")
    if observed >= deadline or open_deadline(conn, season) != target:
        return {"reason": "the target deadline changed or passed during the read"}
    rows, issues = parse(events, observed)
    result = odds.store(conn, season, rows, URL, hashlib.sha256(response.content).hexdigest(), observed,
                        source=SOURCE, target_gameweek=week)
    return {**result, "gameweek": week, "feed_events": len(events), "feed_issues": dict(issues),
            "credits_remaining": response.headers.get("x-requests-remaining", "unknown")}


def main() -> None:
    from fpl_nexus.config import current_season
    from fpl_nexus.db.connection import get_connection

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--if-due", action="store_true", help="call only in the 30 hours before a deadline")
    parser.add_argument("--min-hours", type=float, default=6.0, help="with --if-due: hours between calls")
    args = parser.parse_args()
    if not (key := os.environ.get("ODDS_API_KEY", "").strip("'\"")):
        print("  [odds] The Odds API is not configured (ODDS_API_KEY); nothing read.")
        return
    with get_connection() as conn:
        season = current_season()
        if args.if_due and (reason := due(conn, season, datetime.now(UTC), args.min_hours)):
            print(f"  [odds] The Odds API: not due ({reason}).")
            return
        result = ingest(conn, season, key)
        conn.commit()
        print(f"  [odds] The Odds API: {result}")


if __name__ == "__main__":
    main()
