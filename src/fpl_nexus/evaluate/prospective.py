"""The prospective check: the promotion tests on ledger gameweeks only.

From GW15 of 2026-27 every source's forecast is stored before the deadline
(the prediction ledger). Those gameweeks are the only ones no design decision
has seen. This applies the phase 5 tests to them alone (rule fixed in
docs/model-evaluation.md before any of them was scored):

1. a replay from a fresh £100m squad at the first ledger deadline, under the
   phase 5 replay rules, scores more points than `learned`'s;
2. the pooled top five per position return at least as much;
3. the average error is no more than 0.01 worse.

Nothing is judged until MIN_WEEKS ledger gameweeks are complete. A pass is
the status "prospectively validated", not a promotion.

    python -m fpl_nexus.evaluate.prospective
"""

from __future__ import annotations

import argparse
import json
import sys

import numpy as np
import pandas as pd

from fpl_nexus.evaluate.backtest import (
    INCUMBENT,
    MAE_MARGIN,
    accuracy,
    paired_interval,
    ranking,
    ranking_summary,
    replay,
    season_table,
)
from fpl_nexus.evaluate.ledger import adjusted

FIRST_LEDGER_GW = 15
MIN_WEEKS = 10
CHALLENGERS = ("nexus", "ensemble", "fpl-ep")


def ledger_frame(conn, season: str, gameweeks: list[int]) -> pd.DataFrame:
    """Each source's forecast per player and gameweek, made at that deadline, per fixture, availability applied."""
    rows = conn.execute(
        """select l.source, l.player_code, l.gameweek, l.predicted_points, l.availability,
                  coalesce(s.fixture_count, 1)
           from ledger_predictions l
           left join (select player_code, gameweek, sum(coalesce(fixture_count, 1)) as fixture_count
                      from player_gameweek_stats where season = %s group by player_code, gameweek) s
             on s.player_code = l.player_code and s.gameweek = l.gameweek
           where l.season = %s and l.deadline_gw = l.gameweek and l.gameweek = any(%s)""",
        (season, season, gameweeks)).fetchall()
    frame = pd.DataFrame(rows, columns=["source", "player_code", "gameweek", "points", "availability", "fixtures"])
    if frame.empty:
        return pd.DataFrame(columns=["player_code", "gameweek"])
    frame["value"] = [adjusted(float(p), None if pd.isna(a) else float(a)) / max(int(n), 1)
                      for p, a, n in zip(frame["points"], frame["availability"], frame["fixtures"])]
    # Only the needed columns: pivot_table drops rows with a missing value in any column (availability).
    wide = frame[["player_code", "gameweek", "source", "value"]].pivot_table(
        index=["player_code", "gameweek"], columns="source", values="value", aggfunc="last")
    return wide.reset_index()


def complete_weeks(conn, season: str) -> list[int]:
    from fpl_nexus.advisor.gameweeks import COMPLETED

    return [int(g) for (g,) in conn.execute(
        f"select g.id from gameweeks g where g.season = %s and g.id >= %s and {COMPLETED} order by g.id",
        (season, FIRST_LEDGER_GW)).fetchall()]


def check(conn, season: str, learned_data: dict | None = None) -> dict:
    weeks = complete_weeks(conn, season)
    out = {"season": season, "first_gameweek": FIRST_LEDGER_GW, "weeks_scored": len(weeks), "min_weeks": MIN_WEEKS}
    if len(weeks) < MIN_WEEKS:
        return {**out, "status": "waiting",
                "note": f"{len(weeks)} of {MIN_WEEKS} ledger gameweeks complete; nothing is judged before {MIN_WEEKS}."}
    if learned_data is None:
        from fpl_nexus.advisor.features import load_dataset

        learned_data = load_dataset(conn)
    wide = ledger_frame(conn, season, weeks)
    sources = [s for s in (INCUMBENT, *CHALLENGERS) if s in wide.columns]
    if INCUMBENT not in sources:
        return {**out, "status": "waiting", "note": "No learned forecasts in the ledger for these gameweeks."}
    renamed = {s: s.replace("-", "_") for s in sources}
    learned_frame = wide[["player_code", "gameweek", INCUMBENT]].assign(p60_learned=np.nan)
    nexus_frame = (wide[["player_code", "gameweek", "nexus"]] if "nexus" in wide.columns
                   else wide[["player_code", "gameweek"]].assign(nexus=np.nan)).assign(p60_nexus=np.nan)
    others = [c for c in sources if c not in (INCUMBENT, "nexus")]
    extra = (wide[["player_code", "gameweek", *others]].rename(columns=renamed),) if others else ()
    data = learned_data[season]
    part = {"rows": [r for r in data["rows"] if r["gameweek"] in weeks],
            "examples": [e for e in data["examples"] if e["gameweek"] in weeks]}
    table = season_table(part, nexus_frame, learned_frame, extra)
    sources = [renamed[s] for s in sources]
    core = table[table["core"]]
    metrics = accuracy(core, sources)
    rank_part = ranking_summary(ranking(part["rows"], core, sources))
    replays = {s: replay(table, s) for s in sources}
    base = np.array([w["points"] for w in replays[INCUMBENT]["weeks"]], float)
    result = {}
    for source in sources:
        if source == INCUMBENT:
            continue
        own = np.array([w["points"] for w in replays[source]["weeks"]], float)
        tests = {
            "replay_points": replays[source]["points"] > replays[INCUMBENT]["points"],
            "top_five": rank_part[source]["return"] >= rank_part[INCUMBENT]["return"],
            "error": metrics[source]["all"]["mae"] <= metrics[INCUMBENT]["all"]["mae"] + MAE_MARGIN,
        }
        result[source] = {"tests": tests, "passed": all(tests.values()),
                          "replay_points": replays[source]["points"],
                          "replay_minus_learned_95": paired_interval(own - base, scale=len(base)),
                          "top_five": rank_part[source]["return"], "mae": metrics[source]["all"]["mae"]}
    return {**out, "status": "judged", "gameweeks": weeks,
            "learned": {"replay_points": replays[INCUMBENT]["points"], "top_five": rank_part[INCUMBENT]["return"],
                        "mae": metrics[INCUMBENT]["all"]["mae"]},
            "challengers": result,
            "validated": [s for s, r in result.items() if r["passed"]],
            "note": "Prospectively validated is a status; promotion follows the promotion rule."}


def main() -> None:
    argparse.ArgumentParser(description="The promotion tests on ledger gameweeks only.").parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    from fpl_nexus.config import current_season
    from fpl_nexus.db.connection import get_connection

    with get_connection() as conn:
        print(json.dumps(check(conn, current_season()), indent=2, default=str))


if __name__ == "__main__":
    main()
