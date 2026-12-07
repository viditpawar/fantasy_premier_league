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
version and covers at least COVERAGE_MIN of the pre-deadline player universe. A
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
from collections import Counter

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
from fpl_nexus.evaluate.forecast_runs import read_payload
from fpl_nexus.evaluate.ledger import adjusted

FIRST_LEDGER_GW = 15
MIN_WEEKS = 10
CHALLENGERS = ("nexus", "ensemble", "fpl-ep")
# Fixed on 6 December 2026, before any ledger gameweek was played (audit V3).
COVERAGE_MIN = 0.95


def eligibility(weeks: list[int], runs: dict, universe: dict, forecast: dict, sources) -> dict[str, dict[int, dict]]:
    """Per source and gameweek: does it qualify, and if not, why.

    runs: (source, gameweek) -> (model_version, generated_at, deadline_time)
    universe: gameweek -> player codes known before the deadline; forecast: (source, gameweek) -> codes forecast.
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
            who = universe.get(gameweek, set())
            have = forecast.get((source, gameweek), set())
            coverage = len(who & have) / len(who) if who else 0.0
            if not who:
                reasons.append("no candidate universe")
            elif run is not None and coverage < COVERAGE_MIN:
                reasons.append(f"covers {coverage:.1%} of the pre-deadline player universe (needs {COVERAGE_MIN:.0%})")
            out.setdefault(source, {})[gameweek] = {
                "eligible": not reasons, "reasons": reasons, "coverage": round(coverage, 4),
                "missing": len(who - have), "model_version": run[0] if run else None}
    return out


def archived_weeks(conn, season: str, weeks: list[int], sources) -> tuple[dict, dict]:
    """Only complete, versioned archives can establish the pre-deadline candidate pool."""
    runs, inputs, forecasts = {}, {}, {}
    rows = conn.execute(
        """select distinct on (r.source, r.deadline_gw) r.source, r.deadline_gw, r.model_version, r.generated_at,
                  r.deadline_time, r.input_digest, r.output_digest
           from forecast_runs r join gameweeks g on g.season = r.season and g.id = r.deadline_gw
           where r.season = %s and r.deadline_gw = any(%s) and r.source = any(%s)
             and r.recorded_at < r.deadline_time and r.deadline_time = g.deadline_time
           order by r.source, r.deadline_gw, r.recorded_at desc""", (season, weeks, list(sources)))
    for source, week, version, generated, deadline, input_digest, output_digest in rows:
        key = source, week
        runs[key] = (version, generated, deadline)
        inputs[key] = read_payload(conn, input_digest)
        forecasts[key] = {code: (p, availability) for code, gw, p, _, availability in read_payload(conn, output_digest)
                          if gw == week}
    actual = {}
    for week, fixture in conn.execute(
            "select gameweek, id from fixtures where season = %s and gameweek = any(%s)", (season, weeks)):
        actual.setdefault(week, set()).add(fixture)
    report, archived = {}, {}
    for week in weeks:
        incumbent = (INCUMBENT, week)
        universe = {p[0]: p[1:5] for p in inputs.get(incumbent, {}).get("player_universe", [])}
        for source in sources:
            key = source, week
            have = forecasts.get(key, {})
            item = eligibility([week], runs, {week: set(universe)}, {key: set(have)}, (source,))[source][week]
            captured = inputs.get(key, {})
            fixtures = [r for r in captured.get("fixtures", []) if r["gameweek"] == week]
            prices = {p[0]: p[1:5] for p in captured.get("player_universe", [])}
            if not universe:
                item["reasons"].append("no pre-deadline champion player universe")
            if universe != prices:
                item["reasons"].append("candidate identity, price or club snapshot differs from the champion")
            if {r["fixture_id"] for r in fixtures} != actual.get(week, set()):
                item["reasons"].append("forecast fixture IDs differ from played fixture IDs")
            item["eligible"] = not item["reasons"]
            report.setdefault(source, {})[week] = item
            counts = Counter(club for r in fixtures for club in (r["home_code"], r["away_code"]))
            if item["eligible"]:
                archived[key] = {code: (adjusted(p, availability) / max(counts[prices[code][3]], 1), *prices[code],
                                        counts[prices[code][3]])
                                 for code, (p, availability) in have.items() if code in prices}
    return report, archived


def first_comparable_block(report: dict, source: str) -> list[int]:
    """Freeze the first ten consecutive weeks with one version of each model."""
    blocks: list[list[int]] = []
    previous = None
    for week in common_weeks(report, source):
        versions = tuple(report[s][week]["model_version"] for s in (INCUMBENT, source))
        if previous == (week - 1, versions):
            blocks[-1].append(week)
        else:
            blocks.append([week])
        previous = week, versions
        if len(blocks[-1]) == MIN_WEEKS:
            return blocks[-1]
    return max(blocks, key=len, default=[])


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
    report, archived = archived_weeks(conn, season, weeks, (INCUMBENT, *CHALLENGERS))
    out["eligibility"] = report
    result = {}
    for original in CHALLENGERS:
        source = original.replace("-", "_")
        common = first_comparable_block(report, original)
        summary = {"qualifying_weeks": common, "versions": sorted({report[original][gw]["model_version"]
                                                                    for gw in common})}
        if len(common) < MIN_WEEKS:
            result[source] = {**summary, "status": "waiting", "passed": False,
                              "note": f"{len(common)} of {MIN_WEEKS} consecutive, comparable gameweeks."}
            continue
        data = learned_data[season]
        state = {(code, gw): values[1:] for gw in common for code, values in archived[(INCUMBENT, gw)].items()}
        actual = []
        mismatched = 0
        for row in data["rows"]:
            pre = state.get((row["player_code"], row["gameweek"]))
            if pre is None:
                continue
            team, position, price, _, fixtures = pre
            if fixtures != row["fixture_count"] or price is None or price <= 0:
                mismatched += 1
                continue
            actual.append({**row, "team_id": team, "position": {1: "GKP", 2: "DEF", 3: "MID", 4: "FWD"}[position],
                           "value": price})
        def frame(name, column, weeks=common):
            return pd.DataFrame([(code, gw, row[0]) for gw in weeks for code, row in archived[(name, gw)].items()],
                                columns=["player_code", "gameweek", column])
        part = {"rows": actual, "examples": [e for e in data["examples"] if e["gameweek"] in common]}
        champ = frame(INCUMBENT, INCUMBENT).assign(p60_learned=np.nan)
        nx = (frame(original, "nexus") if original == "nexus"
              else champ[["player_code", "gameweek"]].assign(nexus=np.nan)).assign(p60_nexus=np.nan)
        extra = () if original == "nexus" else (frame(original, source),)
        table = season_table(part, nx, champ, extra)
        comparison = compare(table, part["rows"], source, common)
        result[source] = {**summary, "status": "judged", "fixture_or_price_mismatches": mismatched, **comparison}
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
    in_weeks["comparison_forecasts_complete"] = both
    in_weeks["core"] = both & has_fixture
    played = has_fixture & (in_weeks["minutes"] > 0)
    missing = {"learned_only": int((played & in_weeks[INCUMBENT].notna() & in_weeks[source].isna()).sum()),
               f"{source}_only": int((played & in_weeks[INCUMBENT].isna() & in_weeks[source].notna()).sum()),
               "neither": int((played & in_weeks[INCUMBENT].isna() & in_weeks[source].isna()).sum())}
    core = in_weeks[in_weeks["core"]]
    if core.empty or set(core["gameweek"]) != set(weeks):
        return {"status": "waiting", "passed": False, "note": "no common fixture sample for one or more gameweeks",
                "missing_played_rows": missing, "rows": len(core)}
    pair = [INCUMBENT, source]
    metrics = accuracy(core, pair)
    rank_part = ranking_summary(ranking([r for r in rows if r["gameweek"] in weeks], core, pair))
    replays = {s: replay(in_weeks, s, strict=True) for s in pair}
    missing_owned = {s: value for s, value in replays.items() if "unavailable_week" in value}
    if missing_owned:
        return {"status": "waiting", "passed": False, "missing_owned": missing_owned,
                "missing_played_rows": missing, "rows": len(core)}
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
