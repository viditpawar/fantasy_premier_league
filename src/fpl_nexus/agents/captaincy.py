"""The captain decision, with its evidence: every model, the simulated range, the market and the record.

The current model alone may not take the armband from the manager's preferred
captain on a modest edge. The rival must also be rated higher by every
challenger, or lead by more than `CLEAR_EDGE`. In 2023-26 deadline forecasts
the champion under-forecast the usual premium captain by over a point a match,
and rivals it rated up to a point higher scored less than he did.
"""

from __future__ import annotations

import os
from pathlib import Path

CLEAR_EDGE = 2.0
SOURCES = ("learned", "nexus", "ensemble", "fpl-ep")


def held_margin(forecasts: dict[str, dict[int, float]], preferred: int, rival: int,
                sources: tuple[str, ...] = ("nexus", "ensemble")) -> float | None:
    """The margin that keeps the preferred captain, or None when the rival has earned the armband."""
    votes = [(forecasts[s][rival], forecasts[s][preferred]) for s in sources
             if rival in forecasts.get(s, {}) and preferred in forecasts.get(s, {})]
    if votes and all(theirs > his for theirs, his in votes):
        return None
    return CLEAR_EDGE


def forecasts(conn, season: str, target: int, codes: list[int]) -> dict[str, dict[int, float]]:
    out: dict[str, dict[int, float]] = {}
    for source, code, value in conn.execute(
            """select source, player_code, predicted_points * coalesce(availability, 1) from ledger_predictions
               where season = %s and deadline_gw = %s and gameweek = %s and source = any(%s) and player_code = any(%s)""",
            (season, target, target, list(SOURCES), codes)).fetchall():
        out.setdefault(source, {})[int(code)] = round(float(value), 2)
    return out


def compare(conn, season: str, target: int, starters: list[dict], captain: dict, vice: dict | None,
            note: str | None = None) -> dict:
    """The captain, the vice and the next best starter side by side."""
    ranked = sorted((p for p in starters if p.get("player_code") and p.get("predicted") is not None),
                    key=lambda p: -p["predicted"])
    chosen = [p for p in (captain, vice) if p]
    ids = {p["player_id"] for p in chosen}
    chosen += [p for p in ranked if p["player_id"] not in ids][:max(0, 3 - len(chosen))]
    codes = [p["player_code"] for p in chosen]
    models = forecasts(conn, season, target, codes)
    outlook = {r[0]: r[1:] for r in conn.execute(
        """select player_code, mean, p10, p50, p90, blank, haul, fixture from nexus_outlook
           where season = %s and gameweek = %s and player_code = any(%s)""", (season, target, codes)).fetchall()}
    starts = dict(conn.execute("select player_code, p_start from nexus_minutes where season = %s and gameweek = %s"
                               " and player_code = any(%s)", (season, target, codes)).fetchall())
    history: dict[int, list] = {}
    for code, week, points, minutes, xg, xa in conn.execute(
            """select player_code, gameweek, sum(total_points), sum(minutes), sum(expected_goals), sum(expected_assists)
               from player_gameweek_stats where season = %s and gameweek < %s and player_code = any(%s)
               group by 1, 2 order by 2""", (season, target, codes)).fetchall():
        history.setdefault(code, []).append((week, int(points), int(minutes), float(xg or 0), float(xa or 0)))
    # Bookmakers' expected goals for the player's club, averaged over the stored feeds.
    club_goals = {code: float(goals) for code, goals in conn.execute(
        """select p.code, avg(case when f.team_h = p.team_id then o.home_goals else o.away_goals end)
           from players p join fixtures f on f.season = p.season and f.gameweek = %s and p.team_id in (f.team_h, f.team_a)
           join fixture_odds o on o.season = f.season and o.fixture_id = f.id
           where p.season = %s and p.code = any(%s) and o.home_goals is not null group by 1""",
        (target, season, codes)).fetchall() if goals is not None}
    rows = []
    for p in chosen:
        code = p["player_code"]
        played = [h for h in history.get(code, []) if h[2] > 0]
        minutes = sum(h[2] for h in played)
        sim = outlook.get(code)
        rows.append({
            "player": p["player"], "player_code": code, "team": p.get("team"),
            "role": "captain" if p is captain else "vice" if p is vice else "option",
            "models": {s: models[s][code] for s in SOURCES if code in models.get(s, {})},
            "range": None if sim is None else {"mean": round(float(sim[0]), 2), "p10": float(sim[1]), "p50": float(sim[2]),
                                               "p90": float(sim[3]), "blank": round(float(sim[4]), 3),
                                               "haul": round(float(sim[5]), 3)},
            "fixture": None if sim is None else sim[6],
            "p_start": None if starts.get(code) is None else round(float(starts[code]), 3),
            "club_goals": None if code not in club_goals else round(club_goals[code], 2),
            "form": [{"gameweek": h[0], "points": h[1]} for h in history.get(code, [])],
            "season": None if not played else {
                "matches": len(played), "average": round(sum(h[1] for h in played) / len(played), 1),
                "returns": sum(h[1] >= 5 for h in played), "blanks": sum(h[1] <= 2 for h in played),
                "xgi90": round(90 * sum(h[3] + h[4] for h in played) / minutes, 2) if minutes else None},
        })
    averages = {r["player"]: sum(r["models"].values()) / len(r["models"]) for r in rows if r["models"]}
    best = {s: max((r for r in rows if s in r["models"]), key=lambda r: r["models"][s])["player"]
            for s in SOURCES if any(s in r["models"] for r in rows)}
    backing = [s for s, name in best.items() if name == captain["player"]]
    summary = (f"{captain['player']} is captain; {len(backing)} of {len(best)} forecasts rank this pick first." if best
               else f"{captain['player']} is captain; no model comparison is recorded.")
    path = os.environ.get("FPL_CAPTAIN_OPINION")
    opinion = Path(path).read_text(encoding="utf-8").strip() if path and Path(path).is_file() else None
    return {"status": "ok" if len(backing) == len(best) else "warn", "summary": summary, "players": rows,
            "first_choice": best, "averages": {k: round(v, 2) for k, v in averages.items()}, "note": note,
            "opinion": opinion}
