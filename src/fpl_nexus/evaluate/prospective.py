"""The prospective check: the promotion tests on ledger gameweeks only.

From GW15 of 2026-27 every source's forecast is stored before the deadline
(the prediction ledger). Those gameweeks are the only ones no design decision
has seen. This applies the phase 5 tests to them alone (rule fixed in
docs/model-evaluation.md before any of them was scored):

1. a replay from a fresh £100m squad at the first ledger deadline, under the
   phase 5 replay rules, scores more points than `learned`'s;
2. the pooled top five per position return at least as much;
3. the average error is no more than 0.01 worse.

Nothing is judged until MIN_WEEKS ledger gameweeks qualify for the pair being
compared (audit V3). A gameweek qualifies for a source when its results are
complete, the source's forecast was recorded before the deadline with a model
version, and it covers at least COVERAGE_MIN of the players who played. A
challenger is compared with the champion only on gameweeks that qualify for
both, and only on player-gameweeks both forecast: identical samples. Missing
forecasts are counted and reported, never scored as zero. A pass is the
status "prospectively validated", not a promotion.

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
# Fixed on 6 December 2026, before any ledger gameweek was played (audit V3).
COVERAGE_MIN = 0.95


def eligibility(weeks: list[int], runs: dict, played: dict, forecast: dict, sources) -> dict[str, dict[int, dict]]:
    """Per source and gameweek: does it qualify, and if not, why.

    runs: (source, gameweek) -> (model_version, generated_at, deadline_time)
    played: gameweek -> player codes with minutes; forecast: (source, gameweek) -> codes forecast.
    """
    out: dict[str, dict[int, dict]] = {}
    for source in sources:
        for gameweek in weeks:
            reasons = []
            run = runs.get((source, gameweek))
            if run is None:
                reasons.append("no forecast recorded")
            else:
                version, generated, deadline = run
                if not version:
                    reasons.append("model version unknown")
                if generated >= deadline:
                    reasons.append("recorded after the deadline")
            who = played.get(gameweek, set())
            have = forecast.get((source, gameweek), set())
            coverage = len(who & have) / len(who) if who else 0.0
            if not who:
                reasons.append("no results")
            elif run is not None and coverage < COVERAGE_MIN:
                reasons.append(f"covers {coverage:.1%} of players who played (needs {COVERAGE_MIN:.0%})")
            out.setdefault(source, {})[gameweek] = {
                "eligible": not reasons, "reasons": reasons, "coverage": round(coverage, 4),
                "missing": len(who - have), "model_version": run[0] if run else None}
    return out


def week_eligibility(conn, season: str, weeks: list[int], sources) -> dict[str, dict[int, dict]]:
    runs = {(source, gw): (version, generated, deadline) for source, gw, version, generated, deadline in conn.execute(
        """select source, deadline_gw, model_version, generated_at, deadline_time from ledger_runs
           where season = %s and deadline_gw = any(%s)""", (season, weeks)).fetchall()}
    played: dict[int, set] = {}
    for gameweek, code in conn.execute(
            """select gameweek, player_code from player_gameweek_stats where season = %s and gameweek = any(%s)
               group by gameweek, player_code having sum(minutes) > 0""", (season, weeks)).fetchall():
        played.setdefault(gameweek, set()).add(code)
    forecast: dict[tuple, set] = {}
    for source, gameweek, code in conn.execute(
            """select source, gameweek, player_code from ledger_predictions
               where season = %s and deadline_gw = gameweek and gameweek = any(%s)""", (season, weeks)).fetchall():
        forecast.setdefault((source, gameweek), set()).add(code)
    return eligibility(weeks, runs, played, forecast, sources)


def common_weeks(report: dict, source: str, incumbent: str = INCUMBENT) -> list[int]:
    return sorted(gw for gw, part in report.get(source, {}).items()
                  if part["eligible"] and report.get(incumbent, {}).get(gw, {}).get("eligible"))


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
    if frame.duplicated(["source", "player_code", "gameweek"]).any():
        raise ValueError("A source has two forecasts for one player and gameweek; the ledger's key forbids this.")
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
    report = week_eligibility(conn, season, weeks, (INCUMBENT, *CHALLENGERS))
    out["eligibility"] = {source: {gw: part for gw, part in parts.items()} for source, parts in report.items()}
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
    result = {}
    for original in sources:
        if original == INCUMBENT:
            continue
        source = renamed[original]
        common = common_weeks(report, original)
        summary = {"qualifying_weeks": common, "versions": sorted({report[original][gw]["model_version"]
                                                                    for gw in common})}
        if len(common) < MIN_WEEKS:
            result[source] = {**summary, "status": "waiting", "passed": False,
                              "note": f"{len(common)} of {MIN_WEEKS} qualifying gameweeks for {original} and learned."}
            continue
        result[source] = {**summary, "status": "judged", **compare(table, part["rows"], source, common)}
    judged = {s: r for s, r in result.items() if r["status"] == "judged"}
    return {**out, "status": "judged" if judged else "waiting", "gameweeks": weeks,
            "challengers": result,
            "validated": [s for s, r in judged.items() if r["passed"]],
            "note": "Prospectively validated is a status; promotion follows the promotion rule."}


def compare(table: pd.DataFrame, rows: list[dict], source: str, weeks: list[int]) -> dict:
    """The three tests for one challenger against learned, on identical player-gameweeks of `weeks`.

    A row enters only if both forecast it; rows where either is missing are
    counted, not scored. The replays buy from the same pool and skip the
    gameweeks that do not qualify, for both.
    """
    in_weeks = table[table["gameweek"].isin(weeks)].copy()
    has_fixture = in_weeks["fixture_count"] > 0
    both = in_weeks[INCUMBENT].notna() & in_weeks[source].notna()
    in_weeks["core"] = both & has_fixture
    played = has_fixture & (in_weeks["minutes"] > 0)
    missing = {"learned_only": int((played & in_weeks[INCUMBENT].notna() & in_weeks[source].isna()).sum()),
               f"{source}_only": int((played & in_weeks[INCUMBENT].isna() & in_weeks[source].notna()).sum()),
               "neither": int((played & in_weeks[INCUMBENT].isna() & in_weeks[source].isna()).sum())}
    core = in_weeks[in_weeks["core"]]
    pair = [INCUMBENT, source]
    metrics = accuracy(core, pair)
    rank_part = ranking_summary(ranking([r for r in rows if r["gameweek"] in weeks], core, pair))
    replays = {s: replay(in_weeks, s) for s in pair}
    base = np.array([w["points"] for w in replays[INCUMBENT]["weeks"]], float)
    own = np.array([w["points"] for w in replays[source]["weeks"]], float)
    tests = {
        "replay_points": replays[source]["points"] > replays[INCUMBENT]["points"],
        "top_five": rank_part[source]["return"] >= rank_part[INCUMBENT]["return"],
        "error": metrics[source]["all"]["mae"] <= metrics[INCUMBENT]["all"]["mae"] + MAE_MARGIN,
    }
    return {"tests": tests, "passed": all(tests.values()), "rows": len(core),
            "missing_played_rows": missing,
            "replay_points": replays[source]["points"], "learned_replay_points": replays[INCUMBENT]["points"],
            "replay_minus_learned_95": paired_interval(own - base, scale=len(base)),
            "top_five": rank_part[source]["return"], "learned_top_five": rank_part[INCUMBENT]["return"],
            "mae": metrics[source]["all"]["mae"], "learned_mae": metrics[INCUMBENT]["all"]["mae"]}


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
