"""The gameweek brief: one deterministic run that gathers every check before a deadline.

A supervisor runs each step in order. A step that fails is recorded as an error
and the others still run. The steps:

  freshness    ages of the data, predictions, odds, news and ledger
  champion     the advisor's decision (learned-hgb-v3 and its optimizer): transfers, XI, captain, chips
  challengers  Nexus, the ensemble and FPL's own forecast for the same players; disagreements flagged
  decisions    Nexus's and the ensemble's forecasts through the champion's own rules: the call each would make
  market       bookmaker odds against the match model for each starter's fixture
  news         stored news signals for the squad and incoming players
  minutes      the start model's chances for the XI
  verify       legality and safety checks on the recommendation

Only `champion` decides. The other steps add flags for the person to check, and
none of them changes the recommendation. A model may add a critique (opt-in),
stored beside the brief as opinion.

Nothing here touches the FPL account: the brief is advice to act on by hand.
"""

from __future__ import annotations

import math
from collections import Counter
from datetime import UTC, datetime

from fpl_nexus.advisor.model import TRANSFER_TIE_MARGIN, best_lineup, week_score
from fpl_nexus.advisor.rules import available, validate_lineup, validate_squad

STEPS = ("freshness", "champion", "challengers", "decisions", "market", "news", "minutes", "verify")
SENSITIVITY_SCENARIOS = ("misses_week", "out_long", "rotation")
CHALLENGERS = ("nexus", "ensemble", "fpl-ep")
# FPL's own forecast covers one gameweek, too short for the four-week decision, so only these make whole decisions.
DECISION_SOURCES = ("nexus", "ensemble")
# A challenger disagrees when its forecast differs from the champion's by this many points.
DISAGREEMENT_POINTS = 1.5
# Market and model disagree on a clean sheet or a win by this much probability.
MARKET_GAP = 0.10
# A starter whose start chance is below this is flagged as a rotation risk.
ROTATION_RISK = 0.6
# Ages that turn a freshness check from ok to warn, and from warn to fail.
DATA_AGE_HOURS = (6, 24)
NEWS_AGE_HOURS = (6, 24)


def step(status: str, summary: str, **extra) -> dict:
    return {"status": status, "summary": summary, **extra}


def worst(*statuses: str) -> str:
    order = ("ok", "skipped", "warn", "error", "fail")
    return max(statuses, key=order.index, default="ok")


def _age_status(age_hours: float | None, limits: tuple[int, int]) -> str:
    if age_hours is None:
        return "fail"
    return "ok" if age_hours <= limits[0] else "warn" if age_hours <= limits[1] else "fail"


def _hours(now: datetime, moment: datetime | None) -> float | None:
    return None if moment is None else round((now - moment).total_seconds() / 3600, 1)


# --- the champion's decision ------------------------------------------------------------------------------


def choose(decision: dict) -> dict:
    """The option the champion recommends, by the advisor's own rules.

    Candidates are the single moves and the free-transfer plans that pass the
    advisor's bar (a 1.5-point gain per transfer over the horizon and a gain
    next gameweek). The largest gain wins; options within the transfer tie
    margin of it go to the fewest transfers, then to the advisor's own order
    (which prefers usable bench cover). With no candidate, roll.
    """
    options = []
    for o in decision.get("transfer_options", []):
        if o.get("eligible"):
            options.append({"kind": "transfer", "transfers": 1, "horizon_gain": o["horizon_gain"],
                            "next_gameweek_gain": o["next_gameweek_gain"], "bank_after": o["bank_after"],
                            "moves": [{k: o[k] for k in ("player_out", "player_in", "out_id", "in_id")}],
                            "lineup": o["lineup"], "captain_candidates": o["captain_candidates"]})
    for p in (decision.get("squad_plans") or {}).get("plans", []):
        if p.get("eligible") and p.get("kind") == "free_transfers":
            options.append({"kind": "plan", "plan_id": p["plan_id"], "transfers": p["transfers"],
                            "horizon_gain": p["horizon_gain"], "next_gameweek_gain": p["next_gameweek_gain"],
                            "bank_after": p["bank_after"],
                            "moves": [{k: m[k] for k in ("player_out", "player_in", "out_id", "in_id")}
                                      for m in p["moves"]],
                            "lineup": p["lineup"], "captain_candidates": p["captain_candidates"]})
    roll = {"kind": "roll", "transfers": 0, "horizon_gain": 0.0, "next_gameweek_gain": 0.0, "moves": [],
            "lineup": decision["lineup"], "captain_candidates": decision["captain_candidates"]}
    if not options:
        return {**roll, "alternatives": [], "roll": None}
    best = max(o["horizon_gain"] for o in options)
    close = [o for o in options if o["horizon_gain"] >= best - TRANSFER_TIE_MARGIN]
    pick = min(close, key=lambda o: (o["transfers"], options.index(o)))
    others = sorted((o for o in options if o is not pick), key=lambda o: -o["horizon_gain"])[:3]
    # Lineups and captain candidates are kept so the decision ledger can score
    # what rolling and each rejected option would have earned (audit V5).
    return {**pick, "roll": roll,
            "alternatives": [{k: o[k] for k in ("kind", "transfers", "horizon_gain", "next_gameweek_gain", "moves",
                                                "lineup", "captain_candidates")} for o in others]}


def stored_option(option: dict, players: dict[int, dict], known: dict[int, dict]) -> dict:
    """An option as the brief stores it: its gains and moves, plus its XI, bench, captain, vice and positions."""
    lineup = option["lineup"]
    captains = [c for c in option["captain_candidates"] if c in lineup["starters"]]
    ids = list(lineup["starters"]) + list(lineup["bench"])
    return {**{k: option[k] for k in ("kind", "transfers", "horizon_gain", "next_gameweek_gain", "moves")},
            "starters": list(lineup["starters"]), "bench": list(lineup["bench"]),
            "captain": captains[0] if captains else None, "vice": captains[1] if len(captains) > 1 else None,
            "positions": {str(i): (known.get(i) or players.get(i) or {}).get("position") for i in ids}}


def plan_forecast(decision: dict, target: int, player_id: int) -> dict | None:
    """A plan buy's forecast as the plan recorded it (`incoming`: per-week scores from the target week)."""
    for plan in (decision.get("squad_plans") or {}).get("plans", []):
        for detail in plan.get("incoming", []):
            if detail["player_id"] == player_id:
                weeks = range(target, target + len(detail["scores"]))
                return {"predicted_points": dict(zip(weeks, detail["scores"])), "p60": detail.get("p60"),
                        "sample_matches": None, "recent_minutes": detail.get("recent_minutes")}
    return None


def new_squad(context: dict, pick: dict, players: dict[int, dict]) -> list[dict]:
    """The squad after the recommended moves, in the advisor's player format where known.

    A plan can buy a player outside the truncated candidate lists. His raw
    player row has no forecast, so the plan's own record of his scores is
    attached; otherwise the brief would show no prediction for him and its
    what-ifs would count him as zero.
    """
    known = {p["player_id"]: p for p in context["squad"]}
    for pool in context.get("transfer_candidates", {}).values():
        for p in pool:
            known.setdefault(p["player_id"], p)
    out = {m["out_id"]: m["in_id"] for m in pick["moves"]}
    squad = []
    for p in context["squad"]:
        incoming = out.get(p["player_id"])
        if incoming is None:
            squad.append(p)
            continue
        row = known.get(incoming)
        if row is None:
            row = dict(players.get(incoming) or {"player_id": incoming})
            forecast = plan_forecast(context["decision"], context["for_gameweek"], incoming)
            if forecast is not None:
                row["performance"] = forecast
        squad.append({**row, "squad_position": p["squad_position"]})
    return squad


def champion(context: dict, players: dict[int, dict]) -> dict:
    decision = context["decision"]
    pick = choose(decision)
    squad = new_squad(context, pick, players)
    by_id = {p["player_id"]: p for p in squad}
    known = {p["player_id"]: p for p in context["squad"]}
    for pool in context.get("transfer_candidates", {}).values():
        for p in pool:
            known.setdefault(p["player_id"], p)
    target = context["for_gameweek"]
    lineup = pick["lineup"]

    def describe(pid: int) -> dict:
        p = by_id[pid]
        return {"player_id": pid, "player_code": p.get("player_code"), "player": p["player"],
                "team": p.get("team"), "position": p.get("position"),
                "predicted": round(week_score(p, target), 2) if p.get("performance") else None,
                "status": p.get("status"), "chance": p.get("chance_of_playing_next_round")}

    captains = [c for c in pick["captain_candidates"] if c in lineup["starters"]]
    chips = {name: advice for name, advice in (context.get("chip_advice") or {}).items()
             if isinstance(advice, dict) and advice.get("recommended")}
    free = context.get("free_transfers")
    if pick["kind"] == "roll":
        headline = "Roll the free transfer" + ("s" if (free or 0) > 1 else "") + "."
    else:
        moves = "; ".join(f"{m['player_out']} → {m['player_in']}" for m in pick["moves"])
        headline = f"{moves} (+{pick['horizon_gain']:.2f} predicted over {decision['horizon']} gameweeks)."
    captain = describe(captains[0]) if captains else None
    vice = describe(captains[1]) if len(captains) > 1 else None
    if captain:
        headline += f" Captain {captain['player']}" + (f", vice {vice['player']}." if vice else ".")
    for name in chips:
        headline += f" Play {name.replace('_', ' ')}."
    return step(
        "ok", headline,
        model=context.get("ranking_policy", {}).get("learned_version") or context.get("model_version"),
        score_units=decision.get("score_units"),
        action=pick["kind"], transfers=pick["transfers"], moves=pick["moves"],
        horizon=decision["horizon"], horizon_gain=pick["horizon_gain"],
        next_gameweek_gain=pick["next_gameweek_gain"],
        bank_after=pick.get("bank_after", (context.get("budget") or {}).get("bank")),
        free_transfers=free, free_transfers_after=None if free is None else free - pick["transfers"],
        formation=lineup["formation"],
        starters=[describe(i) for i in lineup["starters"]],
        bench=[describe(i) for i in lineup["bench"]],
        captain=captain, vice_captain=vice,
        chips={name: advice.get("reason") for name, advice in chips.items()},
        chip_notes={name: advice.get("reason") for name, advice in (context.get("chip_advice") or {}).items()
                    if isinstance(advice, dict) and not advice.get("recommended")},
        fixture_warnings=lineup.get("warnings", []),
        alternatives=[stored_option(o, players, known) for o in pick["alternatives"]],
        roll=None if pick.get("roll") is None else stored_option(pick["roll"], players, known),
        squad=squad, lineup=lineup,
    )


# --- checks around the decision ----------------------------------------------------------------------------


def freshness(conn, season: str, target: int, deadline: datetime, now: datetime) -> dict:
    checks = []
    refreshed = conn.execute("select completed_at from data_refresh_status where season = %s",
                             (season,)).fetchone()
    age = _hours(now, refreshed[0] if refreshed else None)
    checks.append({"check": "FPL data ingest", "age_hours": age, "status": _age_status(age, DATA_AGE_HOURS)})
    previous = conn.execute("select finished from gameweeks where season = %s and id = %s",
                            (season, target - 1)).fetchone()
    if previous is not None:
        checks.append({"check": f"GW{target - 1} finished", "status": "ok" if previous[0] else "warn",
                       "detail": None if previous[0] else "its results are not in the forecasts yet"})
    run = conn.execute("select model_version, trained_through, generated_at from prediction_runs where season = %s",
                       (season,)).fetchone()
    finished = conn.execute("select max(id) from gameweeks where season = %s and finished", (season,)).fetchone()[0]
    if run:
        behind = (finished or 0) - run[1]
        checks.append({"check": "Champion predictions", "detail": f"{run[0]} trained through GW{run[1]}",
                       "age_hours": _hours(now, run[2]), "status": "ok" if behind <= 0 else "warn"})
    else:
        checks.append({"check": "Champion predictions", "status": "fail", "detail": "none published"})
    fixtures, with_odds = conn.execute(
        """select count(*), count(o.fixture_id) from fixtures f
           left join fixture_odds o on o.season = f.season and o.fixture_id = f.id and o.collected_at <= %s
           where f.season = %s and f.gameweek = %s""", (deadline, season, target)).fetchone()
    checks.append({"check": "Bookmaker odds", "detail": f"{with_odds} of {fixtures} fixtures",
                   "status": "ok" if fixtures and with_odds == fixtures else "warn"})
    news = conn.execute("select max(retrieved_at) from news_items where season = %s", (season,)).fetchone()
    news_age = _hours(now, news[0] if news else None)
    checks.append({"check": "News collected", "age_hours": news_age,
                   "status": "warn" if _age_status(news_age, NEWS_AGE_HOURS) != "ok" else "ok"})
    ledger = conn.execute("select source, generated_at from ledger_runs where season = %s and deadline_gw = %s",
                          (season, target)).fetchall()
    recorded = sorted(source for source, _ in ledger)
    checks.append({"check": "Ledger forecasts", "detail": ", ".join(recorded) or "none",
                   "status": "ok" if "learned" in recorded else "warn"})
    monitor = conn.execute(
        "select checked_at, status, checks from monitor_runs where season = %s order by checked_at desc limit 1",
        (season,)).fetchone() if conn.execute("select to_regclass('public.monitor_runs')").fetchone()[0] else None
    if monitor and _hours(now, monitor[0]) <= 36:
        failing = [f"{c['check']}: {c['value']}" for c in monitor[2] if c["status"] in ("warn", "fail")]
        # A health problem is something to check, not a reason to block: verification decides that.
        checks.append({"check": "Monitoring", "status": "warn" if monitor[1] in ("warn", "fail") else "ok",
                       "detail": "; ".join(failing) if failing else "all health checks pass",
                       "age_hours": _hours(now, monitor[0])})
    else:
        checks.append({"check": "Monitoring", "status": "warn", "detail": "no health check in the last 36 hours"})
    status = worst(*(c["status"] for c in checks))
    stale = [c["check"] for c in checks if c["status"] != "ok"]
    return step(status, "All inputs are fresh." if not stale else "Check: " + ", ".join(stale) + ".",
                checks=checks)


def challengers(conn, season: str, target: int, champion_step: dict) -> dict:
    players = champion_step["starters"] + champion_step["bench"]
    codes = [p["player_code"] for p in players if p["player_code"] is not None]
    rows = conn.execute(
        """select source, player_code, predicted_points from ledger_predictions
           where season = %s and deadline_gw = %s and gameweek = %s and source = any(%s) and player_code = any(%s)""",
        (season, target, target, list(CHALLENGERS), codes)).fetchall()
    forecasts: dict[int, dict[str, float]] = {}
    for source, code, points in rows:
        forecasts.setdefault(code, {})[source] = round(float(points), 2)
    sources = sorted({source for source, _, _ in rows})
    if not sources:
        return step("skipped", "No challenger forecasts are recorded for this gameweek yet.", players=[])
    table, flags = [], []
    for p in players:
        theirs = forecasts.get(p["player_code"], {})
        mean = sum(theirs.values()) / len(theirs) if theirs else None
        gap = None if mean is None or p["predicted"] is None else round(p["predicted"] - mean, 2)
        table.append({"player": p["player"], "champion": p["predicted"], **theirs, "gap": gap})
        if gap is not None and abs(gap) >= DISAGREEMENT_POINTS:
            flags.append(f"{p['player']}: champion {p['predicted']:.1f}, challengers {mean:.1f}")
    starters = champion_step["starters"]
    captain_by = {}
    for source in sources:
        scored = [(forecasts.get(p["player_code"], {}).get(source), p["player"]) for p in starters]
        scored = [s for s in scored if s[0] is not None]
        if scored:
            captain_by[source] = max(scored)[1]
    chosen = (champion_step.get("captain") or {}).get("player")
    differ = {s: c for s, c in captain_by.items() if c != chosen}
    if differ:
        flags.append("Captain: " + ", ".join(f"{s} prefers {c}" for s, c in differ.items()))
    summary = (f"{len(flags)} disagreement(s) of {DISAGREEMENT_POINTS}+ points or on the captain."
               if flags else "The challengers broadly agree with the champion.")
    return step("warn" if flags else "ok", summary, sources=sources, players=table, captain_by=captain_by,
                flags=flags)


def ledger_forecasts(conn, season: str, deadline_gw: int, source: str) -> dict[int, dict]:
    """A source's forecasts as the ledger last recorded them before `deadline_gw`'s deadline, every week kept."""
    rows = conn.execute(
        """select player_code, gameweek, predicted_points, p60 from ledger_predictions
           where season = %s and deadline_gw = %s and source = %s""", (season, deadline_gw, source)).fetchall()
    out: dict[int, dict] = {}
    for code, gameweek, points, p60 in rows:
        entry = out.setdefault(int(code), {"points": {}, "p60": None})
        entry["points"][int(gameweek)] = float(points)
        if int(gameweek) == deadline_gw and p60 is not None:
            entry["p60"] = float(p60)
    return out


def _move_key(moves: list[dict]) -> frozenset:
    return frozenset((m["out_id"], m["in_id"]) for m in moves)


def value_moves(context: dict, players: list[dict], moves: list[dict]) -> dict | None:
    """Any set of moves valued under one context's forecasts, the way the advisor values its plans.

    The best XI plus the captain's second score, summed over the horizon, against
    keeping the squad. `clears_bar` applies the advisor's bar for a plan (1.5 a
    transfer over the horizon and 0.25 next gameweek); `unsupported` lists incoming
    players that this context's evidence check would never buy. None when an
    incoming player is unknown to the context.
    """
    from fpl_nexus.advisor.model import MIN_GAIN
    from fpl_nexus.advisor.optimizer import describe_plan

    if not moves:
        return {"horizon_gain": 0.0, "next_gameweek_gain": 0.0, "clears_bar": True, "unsupported": []}
    squad = context["squad"]
    known = {p["player_id"]: p for p in players}
    incoming = {m["out_id"]: known.get(m["in_id"]) for m in moves}
    if any(p is None for p in incoming.values()):
        return None
    new_squad = [incoming.get(p["player_id"], p) for p in squad]
    target = context["for_gameweek"]
    weeks = list(range(target, target + context["decision"]["horizon"]))
    baseline = [best_lineup(squad, gw) for gw in weeks]
    bank = (context.get("budget") or {}).get("bank") or 0
    plan = describe_plan("compare", "free_transfers", squad, new_squad, weeks, baseline, bank)
    return {"horizon_gain": round(plan["horizon_gain"], 2), "next_gameweek_gain": round(plan["next_gameweek_gain"], 2),
            "clears_bar": plan["horizon_gain"] >= MIN_GAIN * len(moves) and plan["next_gameweek_gain"] >= 0.25,
            "unsupported": [p["player"] for p in incoming.values() if not (p.get("evidence") or {}).get("supported")]}


def _words(moves: list[dict]) -> str:
    return "; ".join(f"{m['player_out']} → {m['player_in']}" for m in moves) or "roll"


def decisions(conn, state: dict | None, context: dict, context_players: list[dict], base: dict,
              players: dict[int, dict], now: datetime, sources: tuple[str, ...] = DECISION_SOURCES) -> dict:
    """Decision-level disagreement (audit R9): each challenger's forecasts through the champion's own rules.

    Prediction and decision policy are kept apart: the squad, bank, free transfers,
    evidence check and transfer bar are the champion's, and only the forecasts
    change (the ledger's last record for this deadline). Both picks are then
    valued under both forecasts with `value_moves`, in the advisor's own units.
    `context_players` are the champion context's enriched players. The
    challengers are not promoted, so nothing here changes the recommendation.
    """
    from fpl_nexus.advisor.context import build_context

    from .sensitivity import differences

    season, target = context["season"], context["for_gameweek"]
    champion_by_champion = value_moves(context, context_players, base["moves"])
    rows = []
    for source in sources:
        forecasts = ledger_forecasts(conn, season, target, source)
        if not forecasts:
            rows.append({"source": source, "error": "no forecast recorded for this deadline"})
            continue
        their_players: list[dict] = []
        try:
            theirs = build_context(conn, state, now=now, forecasts=forecasts, forecast_source=source,
                                   players_out=their_players)
        except ValueError as exc:
            rows.append({"source": source, "error": str(exc)})
            continue
        result = champion(theirs, players)
        rows.append({
            "source": source, "action": result["action"],
            "moves": [{"player_out": m["player_out"], "player_in": m["player_in"]} for m in result["moves"]],
            "captain": (result.get("captain") or {}).get("player"),
            "vice": (result.get("vice_captain") or {}).get("player"),
            # Each pick under each forecast: {"champion": ..., "challenger": ...}.
            "its_pick": {"champion": value_moves(context, context_players, result["moves"]),
                         "challenger": value_moves(theirs, their_players, result["moves"])},
            "champion_pick": {"champion": champion_by_champion,
                              "challenger": value_moves(theirs, their_players, base["moves"])},
            "transfers_change": _move_key(result["moves"]) != _move_key(base["moves"]),
            "captain_change": (result.get("captain") or {}).get("player") != (base.get("captain") or {}).get("player"),
            "changes": differences(base, result),
        })
    done = [r for r in rows if "error" not in r]
    if not done:
        return step("skipped" if all("no forecast" in r["error"] for r in rows) else "error",
                    "No challenger could make a whole decision: " + "; ".join(f"{r['source']}: {r['error']}"
                                                                             for r in rows), decisions=rows)
    differ = [r for r in done if r["transfers_change"] or r["captain_change"]]
    if differ:
        parts = [_disagreement(r) for r in differ]
        summary = "Same rules, different forecasts: " + "; ".join(parts) + "."
    else:
        verb = "makes" if len(done) == 1 else "make"
        summary = (f"{' and '.join(r['source'] for r in done)}, through the same rules, {verb} the same transfers "
                   "and captain.")
    status = "warn" if differ else "error" if len(done) < len(rows) else "ok"
    return step(status, summary, decisions=rows, champion_moves=_words(base["moves"]))


def _gain(value: dict | None) -> str:
    return "?" if value is None else f"{value['horizon_gain']:+.2f}"


def _disagreement(row: dict) -> str:
    if not row["transfers_change"]:
        call = "make the same moves"
    else:
        call = f"make {_words(row['moves'])}" if row["moves"] else "roll"
    text = f"{row['source']} would {call}"
    if row["captain_change"]:
        text += f", captain {row['captain']}"
    if row["transfers_change"]:
        own, champ = row["its_pick"], row["champion_pick"]
        text += (f" ({row['source']}'s forecasts: its pick {_gain(own['challenger'])}, the champion's "
                 f"{_gain(champ['challenger'])}; the champion's forecasts: its pick {_gain(own['champion'])}, "
                 f"the champion's {_gain(champ['champion'])}")
        unsupported = (own["champion"] or {}).get("unsupported")
        if unsupported:
            text += f"; the champion's evidence check would not buy {', '.join(unsupported)}"
        text += ")"
    return text


def poisson_clean_sheet(rate: float) -> float:
    return math.exp(-rate)


def market(conn, season: str, target: int, deadline: datetime, champion_step: dict) -> dict:
    fixtures = conn.execute(
        """select f.id, h.short_name, a.short_name, f.team_h, f.team_a from fixtures f
           join teams h on h.season = f.season and h.id = f.team_h
           join teams a on a.season = f.season and a.id = f.team_a
           where f.season = %s and f.gameweek = %s""", (season, target)).fetchall()
    odds = {r[0]: r[1:] for r in conn.execute(
        """select fixture_id, p_home, p_draw, p_away, home_goals, away_goals, collected_at from fixture_odds
           where season = %s and fixture_id = any(%s) and collected_at <= %s""",
        (season, [f[0] for f in fixtures], deadline)).fetchall()}
    model = {r[0]: r[1:] for r in conn.execute(
        """select distinct on (fixture_id) fixture_id, p_home, p_draw, p_away, home_clean_sheet, away_clean_sheet, model
           from match_forecasts where season = %s and deadline_gw = %s and fixture_id = any(%s)
           order by fixture_id, generated_at desc""", (season, target, [f[0] for f in fixtures])).fetchall()}
    starters_by_club = Counter(p["team"] for p in champion_step["starters"])
    rows, flags = [], []
    for fixture_id, home, away, _, _ in fixtures:
        if home not in starters_by_club and away not in starters_by_club:
            continue
        row = {"fixture": f"{home} v {away}", "starters": starters_by_club.get(home, 0) + starters_by_club.get(away, 0)}
        if fixture_id in model:
            mh, md, ma, mcs_h, mcs_a, name = model[fixture_id]
            row["model"] = {"home_win": float(mh), "draw": float(md), "away_win": float(ma),
                            "home_clean_sheet": float(mcs_h), "away_clean_sheet": float(mcs_a), "name": name}
        if fixture_id in odds:
            oh, od, oa, home_goals, away_goals, collected = odds[fixture_id]
            row["market"] = {"home_win": float(oh), "draw": float(od), "away_win": float(oa),
                             "home_clean_sheet": round(poisson_clean_sheet(float(away_goals)), 3),
                             "away_clean_sheet": round(poisson_clean_sheet(float(home_goals)), 3),
                             "collected_at": collected.isoformat()}
        if "model" in row and "market" in row:
            for key in ("home_win", "away_win", "home_clean_sheet", "away_clean_sheet"):
                gap = row["market"][key] - row["model"][key]
                if abs(gap) >= MARKET_GAP:
                    flags.append(f"{row['fixture']} {key.replace('_', ' ')}: market {row['market'][key]:.0%}, "
                                 f"model {row['model'][key]:.0%}")
        rows.append(row)
    priced = sum("market" in r for r in rows)
    if not rows:
        return step("skipped", "No starter fixtures found.", fixtures=[])
    if not priced:
        return step("skipped", "No bookmaker odds collected for these fixtures yet (they appear on Tuesday and "
                    "Friday afternoons).", fixtures=rows, flags=[])
    summary = (f"Market and model differ by {MARKET_GAP:.0%}+ in {len(flags)} place(s)." if flags
               else f"Market and model agree within {MARKET_GAP:.0%} on {priced} priced fixture(s).")
    return step("warn" if flags else "ok", summary, fixtures=rows, flags=flags)


def news(conn, season: str, champion_step: dict, incoming_codes: list[int]) -> dict:
    from fpl_nexus.news.extract import player_signals

    starters = {p["player_code"]: p["player"] for p in champion_step["starters"]}
    everyone = {p["player_code"]: p["player"] for p in champion_step["starters"] + champion_step["bench"]}
    codes = sorted(set(everyone) | set(incoming_codes))
    signals = player_signals(conn, season, days=4, player_codes=codes)
    flags = []
    for s in signals:
        if s["status"] in ("out", "doubt") and (s["player_code"] in starters or s["player_code"] in incoming_codes):
            role = "starter" if s["player_code"] in starters else "incoming"
            flags.append(f"{s['name']} ({role}): {s['kind']} {s['status']}, confidence {s['confidence']:.2f}, "
                         f"from {', '.join(s['sources'])}")
        elif s["contradiction"]:
            flags.append(f"{s['name']}: sources contradict each other on {s['kind']}")
    items = [{"player": s["name"], "player_code": s["player_code"], "kind": s["kind"], "status": s["status"],
              "confidence": s["confidence"], "confidence_kind": s.get("confidence_kind"),
              "confirmed": s.get("confirmed", False), "newer_than_official": s.get("newer_than_official"),
              "official": s["official"], "sources": s["sources"], "contradiction": s["contradiction"],
              "expected_return": s["expected_return"].isoformat() if s["expected_return"] else None,
              "quote": s["evidence"][0]["quote"], "url": s["evidence"][0]["url"]} for s in signals]
    summary = (f"{len(flags)} news flag(s) on starters or incoming players." if flags
               else f"No negative news on starters or incoming players ({len(items)} signal(s) in 4 days).")
    return step("warn" if flags else "ok", summary, signals=items, flags=flags)


def minutes(conn, season: str, target: int, champion_step: dict) -> dict:
    players = champion_step["starters"] + champion_step["bench"]
    rows = {r[0]: r[1:] for r in conn.execute(
        """select player_code, p_start, p_sub, p_none, expected_minutes from nexus_minutes
           where season = %s and gameweek = %s and player_code = any(%s)""",
        (season, target, [p["player_code"] for p in players])).fetchall()}
    if not rows:
        return step("skipped", "No start chances are published for this gameweek yet.", players=[])
    table, flags = [], []
    starter_codes = {p["player_code"] for p in champion_step["starters"]}
    for p in players:
        if p["player_code"] not in rows:
            continue
        start, sub, none, expected = (float(v) for v in rows[p["player_code"]])
        table.append({"player": p["player"], "starter": p["player_code"] in starter_codes, "p_start": round(start, 3),
                      "p_sub": round(sub, 3), "p_none": round(none, 3), "expected_minutes": round(expected, 1)})
        if p["player_code"] in starter_codes and start < ROTATION_RISK:
            flags.append(f"{p['player']}: {start:.0%} to start")
    summary = (f"{len(flags)} starter(s) below a {ROTATION_RISK:.0%} start chance." if flags
               else f"Every starter is at least {ROTATION_RISK:.0%} likely to start.")
    return step("warn" if flags else "ok", summary, players=table, flags=flags)


def confirmed_absences(news_step: dict | None, codes: dict[int, str]) -> list[str]:
    """Players in `codes` that credible, confirmed, uncontradicted news says will miss the match (audit V10).

    A confirmed "out" counts when the club, the manager or the player is quoted
    by a reliable outlet (extract.validate) and nothing unresolved contradicts
    it, or when such a report is newer than FPL's own status. Uncertain news
    stays a warning in the news step; the champion's forecast is not changed.
    """
    found = []
    for item in (news_step or {}).get("signals", []):
        code = item.get("player_code")
        if code not in codes:
            continue
        newer = item.get("newer_than_official") or {}
        if item["status"] == "out" and item.get("confirmed") and not item.get("official") and not item["contradiction"]:
            found.append(f"{codes[code]} is reported out ({item['kind']}; {', '.join(item['sources'])}: "
                         f"\"{item.get('quote', '')[:120]}\")")
        elif newer.get("status") == "out":
            found.append(f"{codes[code]}: a report newer than FPL's status says out ({newer.get('source')}: "
                         f"\"{str(newer.get('quote', ''))[:120]}\")")
    return found


def verify(context: dict, champion_step: dict, now: datetime, news_step: dict | None = None) -> dict:
    """Legality and safety of the recommendation. Any failure blocks the brief."""
    failures, warnings = [], []
    squad = champion_step["squad"]
    try:
        validate_squad(sorted(squad, key=lambda p: p["squad_position"]))
    except ValueError as exc:
        failures.append(f"Squad: {exc}")
    # FPL allows a fourth player from a club only when a real-life transfer put him there; a move never may.
    clubs = Counter(p["team_id"] for p in squad)
    incoming = {m["in_id"] for m in champion_step["moves"]}
    for p in squad:
        if p["player_id"] in incoming and clubs[p["team_id"]] > 3:
            failures.append(f"Buying {p['player']} puts {clubs[p['team_id']]} players from {p.get('team')} in the squad.")
    try:
        validate_lineup(squad, champion_step["lineup"])
    except (ValueError, KeyError) as exc:
        failures.append(f"Lineup: {exc}")
    bank = champion_step.get("bank_after")
    if bank is not None and bank < 0:
        failures.append(f"Bank after the moves is negative ({bank / 10:.1f}m).")
    free = context.get("free_transfers")
    if free is None:
        warnings.append("Free transfers are unknown (no confirmed state file): the plan cannot be checked for hits.")
    elif champion_step["transfers"] > free:
        failures.append(f"{champion_step['transfers']} transfers with {free} free would cost a points hit.")
    by_id = {p["player_id"]: p for p in squad}
    captain, vice = champion_step.get("captain"), champion_step.get("vice_captain")
    if not captain:
        failures.append("No captain chosen.")
    elif vice and captain["player_id"] == vice["player_id"]:
        failures.append("Captain and vice-captain are the same player.")
    for p in champion_step["starters"]:
        player = by_id[p["player_id"]]
        if not available(player):
            failures.append(f"{p['player']} starts but FPL lists him as unavailable ({player.get('status')}).")
        elif player.get("chance_of_playing_next_round") not in (None, 100):
            warnings.append(f"{p['player']} starts with a {player['chance_of_playing_next_round']}% chance of playing.")
        if player.get("ban_risk"):
            warnings.append(f"{p['player']}: one more booking means a ban.")
    for m in champion_step["moves"]:
        player = by_id.get(m["in_id"], {})
        if (player.get("evidence") or {}).get("supported") is False:
            failures.append(f"{m['player_in']} fails the evidence check.")
    warnings.extend(champion_step.get("fixture_warnings", []))
    at_risk = {p["player_code"]: p["player"] for p in champion_step["starters"]}
    at_risk.update({by_id[m["in_id"]]["player_code"]: m["player_in"] for m in champion_step["moves"]
                    if m["in_id"] in by_id and by_id[m["in_id"]].get("player_code") is not None})
    for absence in confirmed_absences(news_step, at_risk):
        failures.append(f"Confirmed news: {absence}. Rerun with him out (the what-if for him in this brief, "
                        "or set him out in the state file) before acting.")
    deadline = datetime.fromisoformat(context["deadline"])
    if deadline <= now:
        failures.append("The deadline has passed.")
    if not context.get("state_verified"):
        warnings.append("Squad not confirmed: run with a current state file for verified advice.")
    elif context.get("free_transfers_confirmed") is False:
        warnings.append("Free transfers were not confirmed in the app; check them before acting.")
    status = "fail" if failures else "warn" if warnings else "ok"
    summary = ("Blocked: " + failures[0]) if failures else (
        f"Legal and within the rules; {len(warnings)} point(s) to check." if warnings else "Legal; nothing to check.")
    return step(status, summary, failures=failures, warnings=warnings)


# --- supervisor ---------------------------------------------------------------------------------------------


def _players(conn, season: str) -> dict[int, dict]:
    rows = conn.execute(
        """select p.id, p.code, p.web_name, t.short_name, p.team_id, p.element_type, p.status,
                  p.chance_of_playing_next_round, p.now_cost
           from players p join teams t on t.season = p.season and t.id = p.team_id where p.season = %s""",
        (season,)).fetchall()
    positions = {1: "GKP", 2: "DEF", 3: "MID", 4: "FWD"}
    return {r[0]: {"player_id": r[0], "player_code": r[1], "player": r[2], "team": r[3], "team_id": r[4],
                   "position": positions[r[5]], "status": r[6], "chance_of_playing_next_round": r[7],
                   "now_cost": r[8]} for r in rows}


def build_brief(conn, state: dict | None = None, now: datetime | None = None, log=print,
                sensitivity: bool = False) -> dict:
    """Run every step; return the brief. Never raises for a failing step.

    With `sensitivity`, every starter also goes through the what-ifs in
    `agents/sensitivity.py` (about three minutes).
    """
    from fpl_nexus.advisor.context import build_context

    now = now or datetime.now(UTC)
    brief = {"generated_at": now.isoformat(), "steps": {}, "status": "blocked"}
    context_players: list[dict] = []     # every player as the champion sees them (decision-level comparison)
    try:
        context = build_context(conn, state, now=now, players_out=context_players)
    except Exception as exc:  # noqa: BLE001 - the brief reports why it could not decide
        brief["steps"]["champion"] = step("fail", f"The advisor could not run: {exc}")
        brief["headline"] = "No recommendation: " + str(exc)
        return brief
    if state is not None:
        context["free_transfers_confirmed"] = state.get("free_transfers_confirmed", True)
    season, target = context["season"], context["for_gameweek"]
    deadline = datetime.fromisoformat(context["deadline"])
    players = _players(conn, season)
    brief.update(season=season, gameweek=target, deadline=context["deadline"],
                 state_verified=context["state_verified"],
                 free_transfers_confirmed=context.get("free_transfers_confirmed"),
                 strategy=context.get("strategy"), warnings=context.get("warnings", []))
    steps = brief["steps"]

    def run(name, fn, *args):
        try:
            steps[name] = fn(*args)
        except Exception as exc:  # noqa: BLE001 - one failing check must not stop the others
            conn.rollback()
            steps[name] = step("error", f"{type(exc).__name__}: {exc}")
        log(f"  [{name}] {steps[name]['status']}: {steps[name]['summary']}")

    run("freshness", freshness, conn, season, target, deadline, now)
    run("champion", champion, context, players)
    chosen = steps["champion"]
    if chosen["status"] == "error":
        brief["headline"] = "No recommendation: " + chosen["summary"]
        return brief
    incoming = [players[m["in_id"]]["player_code"] for m in chosen["moves"] if m["in_id"] in players]
    run("challengers", challengers, conn, season, target, chosen)
    run("decisions", decisions, conn, state, context, context_players, chosen, players, now)
    run("market", market, conn, season, target, deadline, chosen)
    run("news", news, conn, season, chosen, incoming)
    run("minutes", minutes, conn, season, target, chosen)
    run("verify", verify, context, chosen, now, steps.get("news"))
    if sensitivity:
        from .sensitivity import what_if

        run("sensitivity", what_if, conn, state, chosen, players, now, tuple(SENSITIVITY_SCENARIOS), log)
    # Internal working parts are not part of the stored brief.
    chosen.pop("squad", None)
    chosen.pop("lineup", None)
    verdict = steps["verify"]["status"]
    flags = [s for s in STEPS if steps.get(s, {}).get("status") in ("warn", "error", "fail")]
    brief["status"] = "blocked" if verdict in ("fail", "error") else "check" if flags else "ready"
    brief["headline"] = chosen["summary"]
    brief["to_check"] = [f"{name}: {steps[name]['summary']}" for name in flags if name != "champion"]
    return brief


def save(conn, brief: dict) -> None:
    """Store the brief; earlier briefs for the gameweek are kept as history."""
    import json

    conn.execute(
        """insert into gameweek_briefs (season, gameweek, generated_at, status, champion_model, headline, brief)
           values (%s, %s, %s, %s, %s, %s, %s)""",
        (brief["season"], brief["gameweek"], brief["generated_at"], brief["status"],
         brief["steps"]["champion"].get("model"), brief["headline"], json.dumps(brief, default=str)))
    conn.commit()
