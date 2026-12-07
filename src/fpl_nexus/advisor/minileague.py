"""Mini-league simulation (audit R6): the chance of beating each rival in a gameweek.

Every manager is scored on the same simulated draws by FPL's rules (automatic
substitutions, the armband, Bench Boost and Triple Captain, hits), so players
and matches they share move together. After a deadline rivals' teams are
known. Before it, a rival's team is their previous one, their captain is
uncertain (last week's captain is repeated with chance k, otherwise the XI's
highest simulated mean is captained) and transfers are not modelled.

The rule, fixed before the first run, and its results are in
docs/nexus-roadmap.md ("Mini-league simulation"). A mode is shown only if it
passed there. **Both modes failed on 7 December 2026** (GW2-14): near-even
pairs were won 60% of the time against 50% predicted, and before the deadline
the simulation did worse than an independent normal approximation. So
`outlook` refuses while the stored validation has failed.

    python -m fpl_nexus.advisor.minileague validate     # GW2 to the last finished gameweek, both modes
    python -m fpl_nexus.advisor.minileague              # the latest saved brief's team against each rival

Personal strategy: results are printed on this computer only and written to
no database table or web page (audit V7). Picks are cached under
data/private/ (git-ignored); the validation summary is kept there too.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from collections.abc import Iterator
from itertools import pairwise
from pathlib import Path

import numpy as np

from fpl_nexus.evaluate.team_points import lineup_points

PRIVATE = Path("data/private")
CACHE = PRIVATE / "picks"
VALIDATION = PRIVATE / "minileague-validation.json"
SIMS = 2000
EDGES = np.linspace(0.0, 1.0, 6)
MIN_BIN = 30
CALIBRATION_GAP = 0.10
PRIOR_REPEAT = 0.5
POSITION_NAMES = {1: "GKP", 2: "DEF", 3: "MID", 4: "FWD"}
PAUSE = 0.12


# --- teams and scoring --------------------------------------------------------------------------------------


def team(picks: dict) -> dict:
    """A manager's gameweek team from FPL's picks response, with his net points if the gameweek has been scored."""
    rows = sorted(picks["picks"], key=lambda p: p["position"])
    chip = picks.get("active_chip")
    history = picks.get("entry_history") or {}
    hits = int(history.get("event_transfers_cost") or 0)
    return {"starters": [int(p["element"]) for p in rows[:11]], "bench": [int(p["element"]) for p in rows[11:]],
            "captain": next((int(p["element"]) for p in rows if p.get("is_captain")), None),
            "vice": next((int(p["element"]) for p in rows if p.get("is_vice_captain")), None),
            "multiplier": 3 if chip == "3xc" else 2, "bench_boost": chip == "bboost", "chip": chip, "hits": hits,
            "net": int(history["points"]) - hits if history.get("points") is not None else None}


def before_deadline(previous: dict) -> dict:
    """A rival's team before the deadline: his previous one, with no chip and no hit."""
    return {**previous, "multiplier": 2, "bench_boost": False, "chip": None, "hits": 0, "net": None}


def squad_points(side: dict, position: dict[int, str], points: dict[int, np.ndarray],
                 minutes: dict[int, np.ndarray], sims: int) -> np.ndarray:
    """Net points in every draw. Draws are grouped by which of the 15 played, so each pattern's substitutions
    and armband are worked out once by the shared rules and applied to all its draws."""
    ids = side["starters"] + side["bench"]
    zeros = np.zeros(sims, dtype=np.int32)
    scored = np.stack([np.asarray(points.get(i, zeros), dtype=np.int32) for i in ids])
    played = np.stack([np.asarray(minutes.get(i, zeros)) > 0 for i in ids])
    codes = (played.astype(np.int64) * (1 << np.arange(len(ids), dtype=np.int64))[:, None]).sum(axis=0)
    total = np.zeros(sims, dtype=np.int32)
    for code in np.unique(codes):
        mask = codes == code
        first = int(np.argmax(mask))
        result = lineup_points(side["starters"], side["bench"], side["captain"], side["vice"], position, {},
                               {i: int(played[k, first]) for k, i in enumerate(ids)}, side["multiplier"],
                               side["bench_boost"])
        subtotal = scored[[ids.index(i) for i in result["xi"]]][:, mask].sum(axis=0)
        if result["armband"] is not None:
            subtotal = subtotal + (side["multiplier"] - 1) * scored[ids.index(result["armband"])][mask]
        total[mask] = subtotal
    return total - side["hits"]


def uncertain_captain(side: dict, position: dict[int, str], points: dict[int, np.ndarray],
                      minutes: dict[int, np.ndarray], sims: int, repeat: float,
                      rng: np.random.Generator) -> np.ndarray:
    """A rival's points when his captain is unknown: last week's (if in his XI) with chance `repeat`,
    otherwise his XI's highest simulated mean."""
    means = {i: float(np.mean(points[i])) if i in points else 0.0 for i in side["starters"]}
    top = max(side["starters"], key=lambda i: means[i])
    last = side["captain"] if side["captain"] in side["starters"] else top
    with_last = squad_points({**side, "captain": last}, position, points, minutes, sims)
    if last == top:
        return with_last
    vice = side["vice"] if side["vice"] not in (None, top) else last
    with_top = squad_points({**side, "captain": top, "vice": vice}, position, points, minutes, sims)
    return np.where(rng.random(sims) < repeat, with_last, with_top)


def chance(mine: np.ndarray, theirs: np.ndarray) -> float:
    """P(mine beats theirs) over the shared draws; a tie counts as half."""
    return float(np.mean(mine > theirs) + 0.5 * np.mean(mine == theirs))


def normal_chance(mine: np.ndarray, theirs: np.ndarray) -> float:
    """The baseline: an independent normal approximation from the same means and spreads."""
    spread = math.sqrt(float(np.var(mine) + np.var(theirs)))
    gap = float(np.mean(mine) - np.mean(theirs))
    if spread == 0:
        return 0.5 if gap == 0 else float(gap > 0)
    return 0.5 * (1 + math.erf(gap / (spread * math.sqrt(2))))


def outcome(mine: int, theirs: int) -> float:
    return 1.0 if mine > theirs else 0.5 if mine == theirs else 0.0


def assess(rows: list[dict]) -> dict:
    """Brier scores of the simulation and the baseline, calibration bins, and whether the mode passed the rule."""
    if not rows:
        return {"pairs": 0, "passed": False}
    p = np.array([r["p"] for r in rows])
    base = np.array([r["baseline"] for r in rows])
    y = np.array([r["outcome"] for r in rows])
    bins = []
    for i, (low, high) in enumerate(pairwise(EDGES)):
        inside = (p >= low) & ((p < high) if i < len(EDGES) - 2 else (p <= high))
        n = int(inside.sum())
        item = {"bin": f"{low:.1f}-{high:.1f}", "pairs": n}
        if n:
            item.update(predicted=round(float(p[inside].mean()), 3), observed=round(float(y[inside].mean()), 3))
            item["qualifies"] = n >= MIN_BIN
            item["within"] = abs(item["observed"] - item["predicted"]) <= CALIBRATION_GAP
        bins.append(item)
    brier, brier_base = float(np.mean((p - y) ** 2)), float(np.mean((base - y) ** 2))
    calibrated = all(b["within"] for b in bins if b.get("qualifies"))
    return {"pairs": len(rows), "brier": round(brier, 4), "baseline_brier": round(brier_base, 4),
            "beats_baseline": brier < brier_base, "calibrated": calibrated, "bins": bins,
            "passed": brier < brier_base and calibrated}


# --- data ---------------------------------------------------------------------------------------------------


def cached_picks(client, entry: int, gameweek: int) -> dict | None:
    """A manager's picks for a gameweek, cached locally once the gameweek's deadline has passed."""
    from fpl_nexus.advisor.field import _get

    path = CACHE / f"{entry}-{gameweek}.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    data = _get(client.entry_picks, entry, gameweek)
    time.sleep(PAUSE)
    if data and data.get("picks"):
        CACHE.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data), encoding="utf-8")
        return data
    return None


def previous_team(picks: dict, entry: int, gameweek: int) -> dict | None:
    """The team a rival takes into `gameweek`: last week's, or the one before a Free Hit."""
    last = picks.get((entry, gameweek - 1))
    if last is None:
        return None
    if last.get("active_chip") == "freehit":
        last = picks.get((entry, gameweek - 2))
    return team(last) if last else None


def positions(conn, season: str) -> dict[int, str]:
    return {int(i): POSITION_NAMES[int(t)] for i, t in conn.execute(
        "select id, element_type from players where season = %s and element_type between 1 and 4", (season,)).fetchall()}


def season_draws(conn, season: str, sims: int = SIMS, seed: int = 0) -> Iterator[tuple[int, dict, dict]]:
    """Per gameweek of `season`, each player's simulated points and minutes as of its deadline, by element id."""
    from fpl_nexus.models import nexus
    from fpl_nexus.models.components import Settings
    from fpl_nexus.simulate import bps as bps_model
    from fpl_nexus.simulate import engine
    from fpl_nexus.simulate.report import per_row

    settings = Settings()
    data = nexus.prepare(conn, settings)
    seasons = sorted(data.rows["season"].unique())
    current, holdout = seasons[-1], seasons[-2]
    data.fixtures = nexus.fixture_entries(data.rows, nexus.team_rates(data.matches, sorted({season, holdout, current})))
    target = data.frame[(data.frame["season"] == season) & data.frame.index.isin(data.fixtures.index)]
    minutes = nexus.minutes_for(data, target, season == current)
    ids = {int(code): int(i) for code, i in conn.execute(
        "select code, id from players where season = %s", (season,)).fetchall()}
    for week, inputs in enumerate(nexus.target_weeks(data, target, minutes, settings)):
        params = engine.parameters(inputs, bps_model.fit(data.rows, inputs.cutoff))
        result = engine.simulate(params, sims, inputs.rules, seed=seed + week)
        index = params.index.to_numpy()
        points, labels = per_row(result["points"], index)
        played, _ = per_row(result["minutes"].astype(np.int32), index)
        rows = data.frame.loc[labels]
        weeks = rows["gameweek"].unique()
        if len(weeks) != 1:
            raise ValueError(f"One simulated week held gameweeks {sorted(weeks)}.")
        by_points, by_minutes = {}, {}
        for k, code in enumerate(rows["player_code"].to_numpy()):
            element = ids.get(int(code))
            if element is not None:
                by_points[element], by_minutes[element] = points[k], played[k]
        yield int(weeks[0]), by_points, by_minutes


def rivals_of(conn, season: str, team_id: int) -> list[int]:
    from fpl_nexus.advisor.field import league_rivals

    return sorted({r for members in league_rivals(conn, season, team_id).values() for r in members})


# --- validation ---------------------------------------------------------------------------------------------


def validate(conn, client, season: str, team_id: int, last: int, sims: int = SIMS, log=print) -> dict:
    """Both modes on GW2..`last`, scored against what happened (the rule in docs/nexus-roadmap.md)."""
    position = positions(conn, season)
    rivals = rivals_of(conn, season, team_id)
    picks = {}
    for entry in [team_id, *rivals]:
        for gameweek in range(1, last + 1):
            data = cached_picks(client, entry, gameweek)
            if data is not None:
                picks[(entry, gameweek)] = data
    log(f"  [mini-league] {len(rivals)} rivals, {len(picks)} gameweek teams")
    rng = np.random.default_rng(0)
    after, before, repeats = [], [], []
    for gameweek, points, minutes in season_draws(conn, season, sims):
        if gameweek < 2 or gameweek > last or (team_id, gameweek) not in picks:
            continue
        earlier = [r for g, r in repeats if g < gameweek]
        repeat = sum(earlier) / len(earlier) if earlier else PRIOR_REPEAT
        mine = team(picks[(team_id, gameweek)])
        my_points = squad_points(mine, position, points, minutes, sims)
        for rival in rivals:
            if (rival, gameweek) not in picks:
                continue
            theirs = team(picks[(rival, gameweek)])
            if mine["net"] is None or theirs["net"] is None:
                continue
            result = outcome(mine["net"], theirs["net"])
            their_points = squad_points(theirs, position, points, minutes, sims)
            after.append({"gameweek": gameweek, "p": chance(my_points, their_points),
                          "baseline": normal_chance(my_points, their_points), "outcome": result})
            previous = previous_team(picks, rival, gameweek)
            if previous is not None:
                guess = uncertain_captain(before_deadline(previous), position, points, minutes, sims, repeat, rng)
                before.append({"gameweek": gameweek, "p": chance(my_points, guess),
                               "baseline": normal_chance(my_points, guess), "outcome": result})
            if (rival, gameweek - 1) in picks:
                repeats.append((gameweek, theirs["captain"] == team(picks[(rival, gameweek - 1)])["captain"]))
        log(f"  [mini-league] GW{gameweek}: {sum(r['gameweek'] == gameweek for r in after)} pairs")
    weeks = sorted({r["gameweek"] for r in after})
    report = {"season": season, "gameweeks": [weeks[0], weeks[-1]] if weeks else None, "rivals": len(rivals),
              "sims": sims, "captain_repeat_rate": round(sum(r for _, r in repeats) / len(repeats), 3) if repeats else None,
              "after_deadline": assess(after), "before_deadline": assess(before)}
    PRIVATE.mkdir(parents=True, exist_ok=True)
    VALIDATION.write_text(json.dumps({**report, "validated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())},
                                     indent=1), encoding="utf-8")
    return report


# --- before the deadline ------------------------------------------------------------------------------------


def brief_team(conn, season: str) -> tuple[int, dict]:
    """The latest saved brief's recommended team for its gameweek."""
    row = conn.execute("select gameweek, brief from gameweek_briefs where season = %s order by generated_at desc limit 1",
                       (season,)).fetchone()
    if row is None:
        raise ValueError("No saved brief; run `python -m fpl_nexus.agents brief --save` first.")
    gameweek, brief = row
    brief = brief if isinstance(brief, dict) else json.loads(brief)
    step = brief["steps"]["champion"]
    chips = step.get("chips") or {}
    return int(gameweek), {
        "starters": [int(p["player_id"]) for p in step["starters"]], "bench": [int(p["player_id"]) for p in step["bench"]],
        "captain": (step.get("captain") or {}).get("player_id"), "vice": (step.get("vice_captain") or {}).get("player_id"),
        "multiplier": 3 if "triple_captain" in chips else 2, "bench_boost": "bench_boost" in chips,
        "chip": None, "hits": 0, "net": None}


def outlook(conn, client, season: str, team_id: int, captain: int | None = None, sims: int = 10_000) -> dict:
    """The saved brief's team against each rival's previous team, before the deadline."""
    from fpl_nexus.simulate import report as sim_report

    passed = json.loads(VALIDATION.read_text(encoding="utf-8")) if VALIDATION.exists() else {}
    if not (passed.get("before_deadline") or {}).get("passed"):
        reason = ("the before-deadline mode failed its fixed rule (docs/nexus-roadmap.md, 'Mini-league simulation')"
                  if passed else "no validation stored (run `python -m fpl_nexus.advisor.minileague validate`)")
        return {"shown": False, "reason": reason}
    gameweek, mine = brief_team(conn, season)
    if captain is not None:
        if captain not in mine["starters"]:
            raise ValueError("The captain must be in the brief's XI.")
        mine = {**mine, "captain": captain, "vice": mine["captain"] if mine["captain"] != captain else mine["vice"]}
    live = sim_report.live(conn, sims=sims)
    if live["target"] != gameweek:
        raise ValueError(f"The brief is for GW{gameweek} but the open deadline is GW{live['target']}.")
    table = live["table"]
    points = {int(pid): live["points"][k] for k, pid in enumerate(table["player_id"].to_numpy())}
    minutes = {int(pid): live["minutes"][k] for k, pid in enumerate(table["player_id"].to_numpy())}
    position = positions(conn, season)
    names = dict(conn.execute("select entry_team_id, entry_name from league_standings where season = %s",
                              (season,)).fetchall())
    rng = np.random.default_rng(0)
    repeat = passed.get("captain_repeat_rate") or PRIOR_REPEAT
    my_points = squad_points(mine, position, points, minutes, sims)
    rows = []
    for rival in rivals_of(conn, season, team_id):
        picks = {(rival, g): cached_picks(client, rival, g) for g in (gameweek - 1, gameweek - 2) if g >= 1}
        previous = previous_team({k: v for k, v in picks.items() if v}, rival, gameweek)
        if previous is None:
            continue
        theirs = uncertain_captain(before_deadline(previous), position, points, minutes, sims, repeat, rng)
        rows.append({"rival": names.get(rival, "?"), "chance": round(chance(my_points, theirs), 3),
                     "my_mean": round(float(my_points.mean()), 1), "their_mean": round(float(theirs.mean()), 1)})
    rows.sort(key=lambda r: r["chance"])
    return {"shown": True, "gameweek": gameweek, "captain_repeat_rate": repeat, "rivals": rows,
            "note": "Rivals' transfers are not modelled; their captain is uncertain. Local output only."}


def main() -> None:
    parser = argparse.ArgumentParser(description="Mini-league simulation (audit R6).")
    parser.add_argument("command", nargs="?", choices=["validate", "outlook"], default="outlook")
    parser.add_argument("--through", type=int, help="validate through this gameweek (default: the last finished)")
    parser.add_argument("--captain", type=int, help="outlook with this player id as captain (must start)")
    parser.add_argument("--sims", type=int)
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    from fpl_nexus.api.fpl_client import FPLClient
    from fpl_nexus.config import FPL_TEAM_ID, current_season
    from fpl_nexus.db.connection import get_connection

    if not FPL_TEAM_ID:
        sys.exit("FPL_TEAM_ID is not set.")
    team_id, season, client = int(FPL_TEAM_ID), current_season(), FPLClient()
    with get_connection() as conn:
        if args.command == "validate":
            from fpl_nexus.advisor.gameweeks import LATEST_COMPLETED

            last = args.through or conn.execute(LATEST_COMPLETED, (season,)).fetchone()[0]
            print(json.dumps(validate(conn, client, season, team_id, int(last), args.sims or SIMS), indent=1))
            return
        print(json.dumps(outlook(conn, client, season, team_id, args.captain, args.sims or 10_000), indent=1))


if __name__ == "__main__":
    main()
