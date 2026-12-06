"""Club rotation profiles: how each club's coach picks and changes his side.

The blueprint's "Manager DNA" asks for each coach's habits. FPL publishes no
formations or tactical positions, so this covers what its data does show,
from every finished league match this season:

- changes to the starting XI from the club's previous league match;
- how many players have started at least once;
- the share of starters taken off before 70 minutes;
- substitutes used per match.

Descriptive only: none of this is a model input, and it has not been shown to
improve any forecast. Cup matches between league rounds are not in FPL's data,
so a change "from the previous match" means the previous league match.

    python -m fpl_nexus.models.rotation show      # print the table
    python -m fpl_nexus.models.rotation publish   # store it for the website
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from itertools import pairwise

RECENT = 5
EARLY_OFF = 70


def match_lineups(rows: list[tuple]) -> dict[int, list[dict]]:
    """Per club, its finished matches in kickoff order with starters, early exits and substitutes.

    `rows`: (club, fixture, kickoff, player, minutes, started).
    """
    matches: dict[tuple[int, int], dict] = {}
    for club, fixture, kickoff, player, minutes, started in rows:
        match = matches.setdefault((club, fixture), {"fixture": fixture, "kickoff": kickoff, "starters": set(),
                                                     "early": 0, "subs": 0})
        if started:
            match["starters"].add(player)
            if minutes < EARLY_OFF:
                match["early"] += 1
        elif minutes > 0:
            match["subs"] += 1
    clubs: dict[int, list[dict]] = defaultdict(list)
    for (club, _), match in matches.items():
        if len(match["starters"]) >= 10:      # a usable line-up (11, or 10 after data gaps)
            clubs[club].append(match)
    for played in clubs.values():
        played.sort(key=lambda m: m["kickoff"])
    return dict(clubs)


def profile(matches: list[dict]) -> dict:
    changes = [len(now["starters"] - before["starters"]) for before, now in pairwise(matches)]
    starters = sum(len(m["starters"]) for m in matches)
    used = set().union(*(m["starters"] for m in matches)) if matches else set()
    return {
        "matches": len(matches),
        "changes_per_match": round(sum(changes) / len(changes), 2) if changes else None,
        "changes_recent": round(sum(changes[-RECENT:]) / len(changes[-RECENT:]), 2) if changes else None,
        "players_started": len(used),
        "early_off_share": round(sum(m["early"] for m in matches) / starters, 3) if starters else None,
        "subs_per_match": round(sum(m["subs"] for m in matches) / len(matches), 2) if matches else None,
    }


def load(conn, season: str) -> dict[int, dict]:
    rows = conn.execute(
        """select case when s.was_home then f.team_h else f.team_a end, s.fixture_id, f.kickoff_time,
                  s.player_code, s.minutes, coalesce(s.starts, 0) > 0
           from player_gameweek_stats s
           join fixtures f on f.season = s.season and f.id = s.fixture_id
           where s.season = %s and f.finished and s.fixture_id is not null""", (season,)).fetchall()
    return {club: profile(matches) for club, matches in match_lineups(rows).items()}


def publish(conn, season: str, profiles: dict[int, dict]) -> int:
    conn.execute("delete from club_rotation where season = %s", (season,))
    for club, item in profiles.items():
        conn.execute(
            """insert into club_rotation (season, team_id, matches, changes_per_match, changes_recent, players_started,
                   early_off_share, subs_per_match) values (%s, %s, %s, %s, %s, %s, %s, %s)""",
            (season, club, item["matches"], item["changes_per_match"], item["changes_recent"],
             item["players_started"], item["early_off_share"], item["subs_per_match"]))
    return len(profiles)


def main() -> None:
    parser = argparse.ArgumentParser(description="Club rotation profiles (descriptive).")
    parser.add_argument("command", choices=["show", "publish"])
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    from fpl_nexus.config import current_season
    from fpl_nexus.db.connection import get_connection

    season = current_season()
    with get_connection() as conn:
        profiles = load(conn, season)
        if args.command == "publish":
            print(f"  [rotation] {publish(conn, season, profiles)} clubs")
            conn.commit()
            return
        names = dict(conn.execute("select id, short_name from teams where season = %s", (season,)).fetchall())
    ranked = sorted(profiles.items(), key=lambda item: -(item[1]["changes_per_match"] or 0))
    print(json.dumps({names.get(club, club): item for club, item in ranked}, indent=1))


if __name__ == "__main__":
    main()
