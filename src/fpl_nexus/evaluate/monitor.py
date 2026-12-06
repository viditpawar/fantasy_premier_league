"""Monitoring: ledger scores, decision scores, and health checks with alerts.

    python -m fpl_nexus.evaluate.monitor run      # all three, stored (daily in CI)
    python -m fpl_nexus.evaluate.monitor health   # print the health checks only

1. **Ledger scores.** Every ledger source's forecast for each finished gameweek is
   scored once the gameweek is complete (`ledger.score_gameweek`) and stored in
   `ledger_scores`, so accuracy builds up without anyone running a command.
2. **Decision scores (the decision ledger).** The last brief saved before each
   deadline is scored against what happened:
   - the recommended XI's points, with FPL's automatic substitutions and the
     captain (or vice-captain) doubled;
   - the best XI and captain the same 15 could have fielded (hindsight);
   - regret, the gap between the two;
   - the manager's actual score.
   Stored in `decision_scores`.
3. **Health checks.** Freshness, data quality and drift, each `ok`, `warn` or
   `fail`, stored in `monitor_runs`. The gameweek brief reads the latest run.
   In GitHub Actions, failures and warnings appear as annotations on the run.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from datetime import UTC, datetime

from fpl_nexus.evaluate.team_points import (  # noqa: F401
    autosub,
    best_xi,
    hit_cost,
    lineup_points,
    valid_xi,
)

POSITIONS = {1: "GKP", 2: "DEF", 3: "MID", 4: "FWD"}
# Health thresholds: (warn above, fail above) unless noted.
INGEST_HOURS = (12, 36)
PREDICTION_HOURS = (30, 72)
NEWS_HOURS = (12, 48)
PSI_LIMITS = (0.10, 0.25)          # population stability index between consecutive deadlines
DISAGREEMENT_LIMITS = (1.0, 2.0)   # mean |champion - Nexus| over the 100 highest champion forecasts
BIAS_LIMITS = (0.3, 0.6)           # mean forecast minus actual, last three scored gameweeks


# --- scoring a decision -----------------------------------------------------------------------------------
# The FPL rules live in evaluate/team_points.py (imported at the top; `autosub` and
# `valid_xi` stay importable from here).

SQUAD_CHIPS = ("wildcard", "free_hit")


def _option_points(option: dict, position: dict[int, str], points: dict[int, int], minutes: dict[int, int],
                   multiplier: int, bench_boost: bool, free_transfers: int | None) -> dict:
    """Realised points of one option the brief had before the deadline (roll or an alternative)."""
    known = {**position, **{int(k): v for k, v in (option.get("positions") or {}).items()}}
    out = lineup_points(option["starters"], option["bench"], option.get("captain"), option.get("vice"),
                        known, points, minutes, multiplier, bench_boost)
    hit = hit_cost(option.get("transfers", 0), free_transfers)
    return {"kind": option.get("kind"), "transfers": option.get("transfers", 0),
            "moves": [f"{m['player_out']} -> {m['player_in']}" for m in option.get("moves", [])],
            "predicted_horizon_gain": option.get("horizon_gain"),
            "predicted_next_gameweek_gain": option.get("next_gameweek_gain"),
            "gross": out["points"], "hit_cost": hit, "net": None if hit is None else out["points"] - hit}


def score_brief(brief: dict, points: dict[int, int], minutes: dict[int, int]) -> dict | None:
    """The recommendation's points, its hit cost and net, the options it rejected, and hindsight.

    Returns None when the brief holds no lineup, and a dict with status
    "unavailable" when it is not a legitimate recommendation (blocked by its own
    checks, or a Wildcard or Free Hit whose squad the brief does not hold).
    Hindsight figures (best XI, best captain) are labelled as such; the options
    compared for transfer regret are only those the brief had before the deadline.
    """
    champ = brief.get("steps", {}).get("champion", {})
    starters = [p["player_id"] for p in champ.get("starters", [])]
    bench = [p["player_id"] for p in champ.get("bench", [])]
    if len(starters) != 11 or len(bench) != 4:
        return None
    if brief.get("status") == "blocked":
        return {"status": "unavailable", "reason": "the brief was blocked by its own checks"}
    chips = set(champ.get("chips") or {})
    squad_chip = sorted(chips & set(SQUAD_CHIPS))
    if squad_chip:
        return {"status": "unavailable",
                "reason": f"the brief recommends {squad_chip[0].replace('_', ' ')} but does not hold that chip's squad"}
    multiplier = 3 if "triple_captain" in chips else 2
    bench_boost = "bench_boost" in chips
    position = {p["player_id"]: p["position"] for p in champ["starters"] + champ["bench"]}
    names = {p["player_id"]: p["player"] for p in champ["starters"] + champ["bench"]}
    captain = (champ.get("captain") or {}).get("player_id")
    vice = (champ.get("vice_captain") or {}).get("player_id")
    free = champ.get("free_transfers")
    recommended = lineup_points(starters, bench, captain, vice, position, points, minutes, multiplier, bench_boost)
    hit = hit_cost(champ.get("transfers", 0), free)
    net = None if hit is None else recommended["points"] - hit
    hindsight = best_xi(starters + bench, position, points, multiplier, bench_boost)
    best_in_xi = max(recommended["xi"], key=lambda i: points.get(i, 0))     # captaincy regret: the XI fielded
    best_captain = max(starters + bench, key=lambda i: points.get(i, 0))  # hindsight: anyone in the 15
    armband_points = points.get(recommended["armband"], 0) if recommended["armband"] is not None else 0
    options = [_option_points(o, position, points, minutes, multiplier, bench_boost, free)
               for o in [champ.get("roll")] + list(champ.get("alternatives") or [])
               if o and o.get("starters") and o.get("bench")]
    scored = [o for o in options if o["net"] is not None]
    best_option = max(scored, key=lambda o: o["net"], default=None)
    return {
        "status": "scored",
        "recommended_points": recommended["points"],          # gross: before any transfer cost
        "recommended_hit_cost": hit,
        "recommended_net_points": net,
        "hindsight_points": hindsight["points"],
        "regret": hindsight["points"] - recommended["points"],  # lineup regret, same 15, hindsight
        "captain_regret": (multiplier - 1) * (points.get(best_in_xi, 0) - armband_points),
        "transfer_regret": (None if net is None or best_option is None else max(0, best_option["net"] - net)),
        "captain": names.get(captain), "captain_points": points.get(captain, 0),
        "armband": names.get(recommended["armband"]),
        "best_captain": names.get(best_captain), "best_captain_points": points.get(best_captain, 0),
        "best_captain_in_xi": names.get(best_in_xi),
        "chips": sorted(chips),
        "chip_hindsight": {
            "triple_captain": {"recommended": "triple_captain" in chips, "extra_points": armband_points},
            "bench_boost": {"recommended": bench_boost,
                            "bench_points": sum(points.get(i, 0) for i in bench) if bench_boost else recommended["bench_points"]},
        },
        "moves": champ.get("moves", []),
        "options_before_deadline": options,
        "options_note": ("Roll and alternatives as the brief had them before the deadline."
                         if options else "This brief did not store its alternatives' lineups (saved before 6 Dec 2026)."),
        "autosubs": [names[i] for i in recommended["xi"] if i not in starters],
        "hindsight_formation": hindsight.get("formation"),
    }


def score_decisions(conn, season: str) -> list[dict]:
    """Score, for each finished gameweek, the last valid brief saved before its deadline.

    Briefs blocked by their own checks are skipped in favour of an earlier valid
    one; with none, the gameweek is stored as unavailable, not scored. The
    manager's points are stored gross, with the transfer cost and the net.
    """
    from fpl_nexus.advisor.context import get_team_id
    from fpl_nexus.advisor.gameweeks import COMPLETED

    rows = conn.execute(
        f"""select b.gameweek, b.generated_at, b.brief
            from gameweek_briefs b join gameweeks g on g.season = b.season and g.id = b.gameweek
            where b.season = %s and b.generated_at < g.deadline_time and {COMPLETED}
            order by b.gameweek, b.generated_at desc""", (season,)).fetchall()
    by_week: dict[int, list] = {}
    for gameweek, generated_at, brief in rows:
        by_week.setdefault(gameweek, []).append((generated_at, brief))
    try:
        team_id = get_team_id(conn)
    except Exception:  # noqa: BLE001 - without a team the decision still scores
        team_id = None
    scored = []
    for gameweek, briefs in sorted(by_week.items()):
        stats = conn.execute(
            """select player_id, sum(total_points), sum(minutes) from player_gameweek_stats
               where season = %s and gameweek = %s group by player_id""", (season, gameweek)).fetchall()
        points = {r[0]: int(r[1]) for r in stats}
        minutes = {r[0]: int(r[2]) for r in stats}
        result, generated_at, skipped = None, None, []
        for when, brief in briefs:                      # latest first
            attempt = score_brief(brief, points, minutes)
            if attempt is not None and attempt["status"] == "scored":
                result, generated_at = attempt, when
                break
            skipped.append({"generated_at": str(when),
                            "reason": attempt["reason"] if attempt else "no lineup in the brief"})
        if result is None:
            result, generated_at = {"status": "unavailable", "reason": "no valid brief before the deadline"}, None
        result["skipped_briefs"] = skipped
        actual = conn.execute(
            """select points, event_transfers_cost from manager_gameweek_history
               where team_id = %s and season = %s and gameweek = %s""", (team_id, season, gameweek)).fetchone() if team_id else None
        result["actual_points"] = None if actual is None else actual[0]          # FPL's gameweek points are gross
        result["actual_hit_cost"] = None if actual is None else actual[1]
        result["actual_net_points"] = None if actual is None else actual[0] - (actual[1] or 0)
        conn.execute(
            """insert into decision_scores (season, gameweek, brief_generated_at, recommended_points, hindsight_points,
                   regret, actual_points, details, status, recommended_hit_cost, recommended_net_points,
                   actual_hit_cost, actual_net_points, captain_regret, transfer_regret)
               values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
               on conflict (season, gameweek) do update set brief_generated_at = excluded.brief_generated_at,
                   recommended_points = excluded.recommended_points, hindsight_points = excluded.hindsight_points,
                   regret = excluded.regret, actual_points = excluded.actual_points, details = excluded.details,
                   status = excluded.status, recommended_hit_cost = excluded.recommended_hit_cost,
                   recommended_net_points = excluded.recommended_net_points, actual_hit_cost = excluded.actual_hit_cost,
                   actual_net_points = excluded.actual_net_points, captain_regret = excluded.captain_regret,
                   transfer_regret = excluded.transfer_regret, scored_at = now()""",
            (season, gameweek, generated_at, result.get("recommended_points"), result.get("hindsight_points"),
             result.get("regret"), result["actual_points"], json.dumps(result, default=str), result["status"],
             result.get("recommended_hit_cost"), result.get("recommended_net_points"), result["actual_hit_cost"],
             result["actual_net_points"], result.get("captain_regret"), result.get("transfer_regret")))
        scored.append({"gameweek": gameweek, **result})
    conn.commit()
    return scored


# --- ledger scores ------------------------------------------------------------------------------------------


def score_ledger(conn, season: str) -> list[dict]:
    """Score and store every recorded deadline whose gameweek is complete."""
    from fpl_nexus.advisor.gameweeks import COMPLETED
    from fpl_nexus.evaluate.ledger import score_gameweek

    weeks = [r[0] for r in conn.execute(
        f"""select distinct r.deadline_gw from ledger_runs r join gameweeks g on g.season = r.season and g.id = r.deadline_gw
            where r.season = %s and {COMPLETED} order by 1""", (season,)).fetchall()]
    stored = []
    for gameweek in weeks:
        report = score_gameweek(conn, season, gameweek)
        if not report["played"]:
            continue
        for source, metrics in report["sources"].items():
            conn.execute(
                """insert into ledger_scores (season, gameweek, source, complete, metrics)
                   values (%s, %s, %s, %s, %s)
                   on conflict (season, gameweek, source) do update set complete = excluded.complete,
                       metrics = excluded.metrics, scored_at = now()""",
                (season, gameweek, source, report["complete"], json.dumps(metrics, default=str)))
        stored.append({"gameweek": gameweek, "sources": sorted(report["sources"])})
    conn.commit()
    return stored


# --- health -------------------------------------------------------------------------------------------------


def psi(expected: list[float], actual: list[float], bins: int = 10) -> float | None:
    """Population stability index of `actual` against `expected`, on the expected quantiles."""
    if len(expected) < bins * 5 or len(actual) < bins * 5:
        return None
    ordered = sorted(expected)
    edges = [ordered[int(len(ordered) * q / bins)] for q in range(1, bins)]

    def shares(values):
        counts = [0] * bins
        for v in values:
            counts[sum(v > e for e in edges)] += 1
        return [max(c / len(values), 1e-4) for c in counts]

    e, a = shares(expected), shares(actual)
    return round(sum((x - y) * math.log(x / y) for x, y in zip(a, e)), 4)


def level(value: float | None, limits: tuple[float, float]) -> str:
    if value is None:
        return "skipped"
    return "ok" if value <= limits[0] else "warn" if value <= limits[1] else "fail"


def _age(now: datetime, moment) -> float | None:
    return None if moment is None else round((now - moment).total_seconds() / 3600, 1)


def health(conn, season: str, now: datetime | None = None) -> list[dict]:
    now = now or datetime.now(UTC)
    checks = []

    def add(check, status, value=None, threshold=None, detail=None):
        checks.append({"check": check, "status": status, "value": value, "threshold": threshold, "detail": detail})

    refresh = conn.execute("select completed_at from data_refresh_status where season = %s", (season,)).fetchone()
    age = _age(now, refresh[0] if refresh else None)
    add("FPL ingest age (hours)", level(age, INGEST_HOURS) if age is not None else "fail", age, INGEST_HOURS)
    run = conn.execute("select generated_at, trained_through, gate_passed from prediction_runs where season = %s",
                       (season,)).fetchone()
    age = _age(now, run[0] if run else None)
    add("Champion predictions age (hours)", level(age, PREDICTION_HOURS) if age is not None else "fail", age,
        PREDICTION_HOURS, None if run is None else f"trained through GW{run[1]}, gate {'passed' if run[2] else 'failed'}")
    if run and not run[2]:
        add("Champion gate", "fail", detail="the published model did not pass its gate")
    news = conn.execute("select max(retrieved_at) from news_items where season = %s", (season,)).fetchone()
    age = _age(now, news[0] if news else None)
    add("News collection age (hours)", level(age, NEWS_HOURS), age, NEWS_HOURS)
    target = conn.execute("select min(id) from gameweeks where season = %s and deadline_time > %s", (season, now)).fetchone()[0]
    if target:
        sources = [r[0] for r in conn.execute(
            "select source from ledger_runs where season = %s and deadline_gw = %s", (season, target)).fetchall()]
        missing = sorted({"learned", "nexus", "ensemble", "fpl-ep"} - set(sources))
        add(f"Ledger forecasts for GW{target}", "ok" if not missing else "warn", len(sources), 4,
            "missing: " + ", ".join(missing) if missing else None)
    # Data quality.
    unscored = conn.execute(
        "select count(*) from fixtures where season = %s and finished and (team_h_score is null or team_a_score is null)",
        (season,)).fetchone()[0]
    add("Finished fixtures without a score", "ok" if unscored == 0 else "fail", unscored, 0)
    empty = conn.execute(
        """select count(*) from gameweeks g where g.season = %s and g.finished and not exists
           (select 1 from player_gameweek_stats s where s.season = g.season and s.gameweek = g.id)""", (season,)).fetchone()[0]
    add("Finished gameweeks without player stats", "ok" if empty == 0 else "fail", empty, 0)
    # Drift: the champion's forecasts between consecutive deadlines.
    deadlines = [r[0] for r in conn.execute(
        "select distinct deadline_gw from ledger_runs where season = %s and source = 'learned' order by 1 desc limit 2",
        (season,)).fetchall()]
    if len(deadlines) == 2:
        def forecasts(gw):
            return [float(r[0]) for r in conn.execute(
                """select predicted_points from ledger_predictions
                   where season = %s and deadline_gw = %s and source = 'learned' and gameweek = %s""",
                (season, gw, gw)).fetchall()]
        value = psi(forecasts(deadlines[1]), forecasts(deadlines[0]))
        add(f"Forecast drift GW{deadlines[1]} to GW{deadlines[0]} (PSI)", level(value, PSI_LIMITS), value, PSI_LIMITS)
    else:
        add("Forecast drift (PSI)", "skipped", detail="needs two recorded deadlines")
    if target:
        pairs = conn.execute(
            """select l.predicted_points, n.predicted_points from ledger_predictions l
               join ledger_predictions n on n.season = l.season and n.deadline_gw = l.deadline_gw
                    and n.gameweek = l.gameweek and n.player_code = l.player_code and n.source = 'nexus'
               where l.season = %s and l.deadline_gw = %s and l.gameweek = %s and l.source = 'learned'
               order by l.predicted_points desc limit 100""", (season, target, target)).fetchall()
        value = round(sum(abs(float(a) - float(b)) for a, b in pairs) / len(pairs), 3) if pairs else None
        add("Champion vs Nexus, top 100 (mean gap)", level(value, DISAGREEMENT_LIMITS), value, DISAGREEMENT_LIMITS)
    recent = conn.execute(
        """select gameweek, metrics from ledger_scores where season = %s and source = 'learned' and complete
           order by gameweek desc limit 3""", (season,)).fetchall()
    biases = [float(m["bias"]) for _, m in recent if isinstance(m, dict) and m.get("bias") is not None]
    if biases:
        value = round(sum(biases) / len(biases), 3)
        add("Champion bias, last scored gameweeks", level(abs(value), BIAS_LIMITS), value, BIAS_LIMITS,
            f"{len(biases)} gameweek(s); positive means too many points forecast")
    else:
        add("Champion bias, last scored gameweeks", "skipped", detail="no scored gameweeks yet")
    return checks


def worst(statuses) -> str:
    """The overall status: the worst check that ran; "skipped" only when nothing ran."""
    statuses = list(statuses)
    ran = [s for s in statuses if s != "skipped"]
    if not ran:
        return "skipped" if statuses else "ok"
    order = ("ok", "warn", "fail")
    return max(ran, key=order.index)


def annotate(checks: list[dict]) -> None:
    """GitHub Actions annotations for checks that are not ok."""
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return
    for c in checks:
        if c["status"] in ("warn", "fail"):
            kind = "error" if c["status"] == "fail" else "warning"
            print(f"::{kind} title=FPL Nexus monitor::{c['check']}: {c['value']} {c.get('detail') or ''}".rstrip())


def run(conn, season: str) -> dict:
    ledger = score_ledger(conn, season)
    decisions = score_decisions(conn, season)
    checks = health(conn, season)
    status = worst(c["status"] for c in checks)
    conn.execute("insert into monitor_runs (season, status, checks) values (%s, %s, %s)",
                 (season, status, json.dumps(checks, default=str)))
    conn.commit()
    annotate(checks)
    return {"status": status, "ledger_weeks": [w["gameweek"] for w in ledger],
            "decisions": [d["gameweek"] for d in decisions], "checks": checks}


def main() -> None:
    parser = argparse.ArgumentParser(description="FPL Nexus monitoring.")
    parser.add_argument("command", choices=("run", "health"))
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    from fpl_nexus.config import current_season
    from fpl_nexus.db.connection import get_connection

    season = current_season()
    with get_connection() as conn:
        if args.command == "health":
            checks = health(conn, season)
            annotate(checks)
        else:
            result = run(conn, season)
            checks = result["checks"]
            print(f"  [monitor] {result['status']}; ledger scored: {result['ledger_weeks']}; "
                  f"decisions scored: {result['decisions']}")
    for c in checks:
        value = "" if c["value"] is None else f" = {c['value']}"
        print(f"  {c['status']:<8} {c['check']}{value}" + (f" ({c['detail']})" if c.get("detail") else ""))


if __name__ == "__main__":
    main()
