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

A club's habits can change with its coach (audit R12). `club_coaches` records
each club's coach at every coach ingest. When the coach changed while being
recorded, the profile adds the same figures over the matches kicked off after
the new coach was first seen. Matches between the last sighting of the old
coach and the first of the new one could belong to either, so they are only
counted. Changes before recording began are unknown, so the season figures
can mix coaches.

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


def xi_changes(matches: list[dict]) -> list[int]:
    """Starters in each match (from the second on) who did not start the club's previous league match."""
    return [len(now["starters"] - before["starters"]) for before, now in pairwise(matches)]


def profile(matches: list[dict]) -> dict:
    changes = xi_changes(matches)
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


def regimes(observations: list[tuple]) -> dict[int, dict]:
    """Per club code, from (club_code, observed_at, coach_id, coach_name) rows: the current coach and, when a
    different coach was recorded before him, the window his arrival lies in. A coach is identified by the
    source's id, or by name when the id is missing; a missing coach counts as a coach of its own (none listed)."""
    by_club: dict[int, list[tuple]] = defaultdict(list)
    for code, observed_at, coach_id, name in sorted(observations, key=lambda row: (row[0], row[1])):
        by_club[code].append((observed_at, coach_id if coach_id is not None else name, name))
    out = {}
    for code, seen in by_club.items():
        current = seen[-1][1]
        first = len(seen) - 1
        while first > 0 and seen[first - 1][1] == current:
            first -= 1
        changed = first > 0
        out[code] = {"coach": seen[-1][2], "recorded_from": seen[0][0],
                     "change_after": seen[first - 1][0] if changed else None,
                     "change_by": seen[first][0] if changed else None,
                     "previous": seen[first - 1][2] if changed else None}
    return out


def coach_split(matches: list[dict], regime: dict | None) -> dict:
    """The current coach and, after an observed change, the profile over matches kicked off after the change was
    seen. Each of those matches counts its XI changes against the club's previous league match, the predecessor's
    last included. Matches inside the change window are counted, not assigned."""
    out = {"coach": (regime or {}).get("coach"), "coach_change_after": None, "coach_change_by": None,
           "regime_matches": None, "regime_changes_per_match": None, "regime_early_off_share": None,
           "regime_subs_per_match": None, "ambiguous_matches": None}
    if not regime or regime["change_by"] is None:
        return out
    after, by = regime["change_after"], regime["change_by"]
    since = [i for i, m in enumerate(matches) if m["kickoff"] > by]
    changes = [len(matches[i]["starters"] - matches[i - 1]["starters"]) for i in since if i > 0]
    starters = sum(len(matches[i]["starters"]) for i in since)
    out.update(
        coach_change_after=after, coach_change_by=by, regime_matches=len(since),
        regime_changes_per_match=round(sum(changes) / len(changes), 2) if changes else None,
        regime_early_off_share=round(sum(matches[i]["early"] for i in since) / starters, 3) if starters else None,
        regime_subs_per_match=round(sum(matches[i]["subs"] for i in since) / len(since), 2) if since else None,
        ambiguous_matches=sum(1 for m in matches if after < m["kickoff"] <= by))
    return out


def load(conn, season: str) -> dict[int, dict]:
    rows = conn.execute(
        """select case when s.was_home then f.team_h else f.team_a end, s.fixture_id, f.kickoff_time,
                  s.player_code, s.minutes, coalesce(s.starts, 0) > 0
           from player_gameweek_stats s
           join fixtures f on f.season = s.season and f.id = s.fixture_id
           where s.season = %s and f.finished and s.fixture_id is not null""", (season,)).fetchall()
    codes = dict(conn.execute("select id, code from teams where season = %s", (season,)).fetchall())
    coaches = regimes(conn.execute(
        "select club_code, observed_at, coach_id, coach_name from club_coaches where season = %s",
        (season,)).fetchall())
    return {club: {**profile(matches), **coach_split(matches, coaches.get(codes.get(club)))}
            for club, matches in match_lineups(rows).items()}


def publish(conn, season: str, profiles: dict[int, dict]) -> int:
    conn.execute("delete from club_rotation where season = %s", (season,))
    for club, item in profiles.items():
        conn.execute(
            """insert into club_rotation (season, team_id, matches, changes_per_match, changes_recent, players_started,
                   early_off_share, subs_per_match, coach, coach_change_after, coach_change_by, regime_matches,
                   regime_changes_per_match, regime_early_off_share, regime_subs_per_match, ambiguous_matches)
               values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            (season, club, item["matches"], item["changes_per_match"], item["changes_recent"],
             item["players_started"], item["early_off_share"], item["subs_per_match"], item.get("coach"),
             item.get("coach_change_after"), item.get("coach_change_by"), item.get("regime_matches"),
             item.get("regime_changes_per_match"), item.get("regime_early_off_share"),
             item.get("regime_subs_per_match"), item.get("ambiguous_matches")))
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
    print(json.dumps({names.get(club, club): item for club, item in ranked}, indent=1, default=str))


if __name__ == "__main__":
    main()
