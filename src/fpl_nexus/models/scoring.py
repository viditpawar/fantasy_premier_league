"""FPL scoring rules by season: one definition for predictions and optimization.

The 2025-26 values match FPL's published `game_config.scoring`. Defensive
contribution thresholds are not published there; FPL's points breakdowns award
2 points from 10 clearances, blocks, interceptions and tackles for defenders
and from 12 (recoveries included) for midfielders and forwards. Before 2025-26
there were no defensive contribution points and a goalkeeper's goal was worth 6.
`check` reproduces FPL's own totals from the stored match statistics.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

GKP, DEF, MID, FWD = 1, 2, 3, 4


@dataclass(frozen=True)
class Rules:
    goal: dict[int, int]
    assist: int
    clean_sheet: dict[int, int]
    conceded_per_two: dict[int, int]
    saves_per_three: int
    penalty_save: int
    penalty_miss: int
    yellow: int
    red: int
    own_goal: int
    short_play: int
    long_play: int
    defensive_points: dict[int, int]
    defensive_threshold: dict[int, int]

    def defensive_bonus(self, position: int, count: float | None) -> int:
        threshold = self.defensive_threshold.get(position)
        if not threshold or count is None:
            return 0
        return self.defensive_points[position] if count >= threshold else 0


RULES_2025 = Rules(
    goal={GKP: 10, DEF: 6, MID: 5, FWD: 4},
    assist=3,
    clean_sheet={GKP: 4, DEF: 4, MID: 1, FWD: 0},
    conceded_per_two={GKP: -1, DEF: -1, MID: 0, FWD: 0},
    saves_per_three=1,
    penalty_save=5,
    penalty_miss=-2,
    yellow=-1,
    red=-3,
    own_goal=-2,
    short_play=1,
    long_play=2,
    defensive_points={GKP: 0, DEF: 2, MID: 2, FWD: 2},
    defensive_threshold={DEF: 10, MID: 12, FWD: 12},
)

RULES_BEFORE_2025 = replace(
    RULES_2025,
    goal={GKP: 6, DEF: 6, MID: 5, FWD: 4},
    defensive_points={GKP: 0, DEF: 0, MID: 0, FWD: 0},
    defensive_threshold={},
)


def rules_for(season: str) -> Rules:
    return RULES_2025 if int(season[:4]) >= 2025 else RULES_BEFORE_2025


def match_points(stats: dict, position: int, rules: Rules) -> int:
    """FPL points for one match from its statistics (bonus included)."""
    minutes = stats.get("minutes") or 0
    # Cards count even without minutes (a booking on the bench).
    points = 0 if minutes <= 0 else rules.long_play if minutes >= 60 else rules.short_play
    points += rules.goal[position] * (stats.get("goals_scored") or 0)
    points += rules.assist * (stats.get("assists") or 0)
    points += rules.clean_sheet[position] * (stats.get("clean_sheets") or 0)
    points += rules.conceded_per_two[position] * ((stats.get("goals_conceded") or 0) // 2)
    if position == GKP:
        points += rules.saves_per_three * ((stats.get("saves") or 0) // 3)
    points += rules.penalty_save * (stats.get("penalties_saved") or 0)
    points += rules.penalty_miss * (stats.get("penalties_missed") or 0)
    points += rules.yellow * (stats.get("yellow_cards") or 0)
    points += rules.red * (stats.get("red_cards") or 0)
    points += rules.own_goal * (stats.get("own_goals") or 0)
    points += rules.defensive_bonus(position, stats.get("defensive_contribution"))
    return points + (stats.get("bonus") or 0)


CHECK_QUERY = """
    select s.season, p.element_type, s.minutes, s.goals_scored, s.assists, s.clean_sheets,
        s.goals_conceded, s.saves, s.penalties_saved, s.penalties_missed, s.yellow_cards,
        s.red_cards, s.own_goals, s.defensive_contribution, s.bonus, s.total_points
    from player_gameweek_stats s
    join players p on p.season = s.season and p.code = s.player_code
    where coalesce(s.fixture_count, 1) = 1 and p.element_type between 1 and 4
"""


def check(conn) -> dict[str, dict]:
    """How often the rules reproduce FPL's total, per season (single matches)."""
    names = ("minutes", "goals_scored", "assists", "clean_sheets", "goals_conceded", "saves",
             "penalties_saved", "penalties_missed", "yellow_cards", "red_cards", "own_goals",
             "defensive_contribution", "bonus")
    result: dict[str, dict] = {}
    for row in conn.execute(CHECK_QUERY):
        season, position, *values, total = row
        stats = dict(zip(names, values))
        entry = result.setdefault(season, {"rows": 0, "matched": 0, "examples": []})
        entry["rows"] += 1
        computed = match_points(stats, position, rules_for(season))
        if computed == total:
            entry["matched"] += 1
        elif len(entry["examples"]) < 3:
            entry["examples"].append({"position": position, **stats, "fpl": total, "computed": computed})
    return result


if __name__ == "__main__":
    from fpl_nexus.db.connection import get_connection

    with get_connection() as conn:
        for season, entry in sorted(check(conn).items()):
            share = entry["matched"] / entry["rows"]
            print(f"{season}: {entry['matched']}/{entry['rows']} match ({share:.2%})")
            for example in entry["examples"]:
                print("   ", example)
