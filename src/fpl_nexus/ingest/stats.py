"""Shared shape of `player_gameweek_stats` rows for the live and archive ingests.

Rows are built as dicts and turned into tuples here, so adding a column cannot
shift values into the wrong position.
"""

# Match facts summed across a double gameweek. NULL means the source did not
# report the stat for that season, never zero.
ADDITIVE_STATS = (
    "minutes", "goals_scored", "assists", "clean_sheets", "goals_conceded",
    "own_goals", "penalties_saved", "penalties_missed", "yellow_cards",
    "red_cards", "saves", "bonus", "bps", "influence", "creativity", "threat",
    "ict_index", "total_points", "expected_goals", "expected_assists",
)

# Underlying numbers FPL publishes per match: starts and expected goals
# conceded from 2022-23, defensive contributions (the 2025-26 scoring rule)
# and their parts from 2025-26.
UNDERLYING_STATS = (
    "starts", "expected_goals_conceded", "defensive_contribution",
    "clearances_blocks_interceptions", "recoveries", "tackles",
)

# Price and ownership snapshots, not match facts.
SNAPSHOT_COLUMNS = ("value", "selected", "transfers_in", "transfers_out")

KEY_COLUMNS = ("season", "player_code", "gameweek")

COLUMNS = (
    "season", "player_code", "player_id", "gameweek", "fixture_id", "team_id",
    "opponent_team_id", "was_home",
    *(name for name in ADDITIVE_STATS if not name.startswith("expected_")),
    *SNAPSHOT_COLUMNS,
    "expected_goals", "expected_assists", "fixture_count",
    *UNDERLYING_STATS,
)


def upsert_sql(columns: tuple[str, ...] = COLUMNS, keep_first_snapshot: bool = False) -> str:
    """Insert-or-update for the given columns.

    With `keep_first_snapshot`, an existing price/ownership value wins: the
    live ingest captures it just after the deadline, and later runs must
    neither erase it nor overwrite it with next week's price.
    """
    updates = []
    for name in columns:
        if name in KEY_COLUMNS:
            continue
        if keep_first_snapshot and name in SNAPSHOT_COLUMNS:
            updates.append(f"{name} = COALESCE(player_gameweek_stats.{name}, EXCLUDED.{name})")
        else:
            updates.append(f"{name} = EXCLUDED.{name}")
    return (
        f"INSERT INTO player_gameweek_stats ({', '.join(columns)})\n"
        f"VALUES ({', '.join(['%s'] * len(columns))})\n"
        f"ON CONFLICT ({', '.join(KEY_COLUMNS)}) DO UPDATE SET\n    "
        + ",\n    ".join(updates)
    )


def as_tuple(row: dict, columns: tuple[str, ...] = COLUMNS) -> tuple:
    missing = [name for name in columns if name not in row]
    if missing:
        raise KeyError(f"stats row is missing {missing}")
    return tuple(row[name] for name in columns)
