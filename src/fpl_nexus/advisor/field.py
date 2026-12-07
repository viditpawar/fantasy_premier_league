"""Effective ownership in the top 10,000, and rank odds against it (backlog D3).

Rank moves with the points of the managers around you. A player's effective
ownership (EO) in a group is his average multiplier there: 0 benched, 1
started, 2 captained, 3 on a Triple Captain, in percent.

- **Field:** `size` managers drawn at random from the overall top `rank_limit`
  (whole standings pages of 50). Only totals are kept, never manager ids or
  names.
- **Estimate:** a gameweek's picks are hidden until its deadline, so the EO
  for the next deadline is estimated by the field's picks for the last one.
- **Rank odds:** from the Monte Carlo draws for the open deadline, a lineup's
  points against the field's EO-weighted points.

The rule and validation are in docs/nexus-roadmap.md (D3). A report, not a
model input.

**Mini-league rivals:** after a deadline, rivals' picks are public, so their
EO for that gameweek is exact, not estimated. For each classic league whose
stored standings include the manager, the rivals are every other stored member
(leagues of up to LEAGUE_FULL) or those within LEAGUE_WINDOW places. Only
totals per player are stored (`league_rival_eo`).

    python -m fpl_nexus.advisor.field validate --gameweek 14   # estimate GW14 from GW13, same managers
    python -m fpl_nexus.advisor.field sample --gameweek 14     # the field's EO for one gameweek (cached)
    python -m fpl_nexus.advisor.field odds                     # the latest brief's XI against the field
    python -m fpl_nexus.advisor.field league                   # mini-league rivals' EO for the last deadline
    python -m fpl_nexus.advisor.field record                   # keep the field's EO for the last deadline (once)

**Recorded field (audit R6):** `record` stores each deadline's field totals in
`field_samples` and `field_eo` (append-only, no manager ids), once per
deadline and at least RECORD_DELAY_HOURS after it (FPL's picks endpoint is
unavailable for a while after a deadline). They are training data for an
effective-ownership model; nothing reads them for advice yet.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
import time
from collections import Counter
from pathlib import Path

import numpy as np

from .elite import CACHE_DIR, OVERALL_LEAGUE

RANK_LIMIT = 10_000
SIZE = 500
PAGE = 50
PAUSE = 0.12
VALIDATION_MIN_EO = 10.0
VALIDATION_MAE = 5.0
LEAGUE_FULL = 50
RECORD_DELAY_HOURS = 1
LEAGUE_WINDOW = 10


def _get(call, *args, tries: int = 5):
    """An FPL request with backoff on rate limits and server errors."""
    import requests

    for attempt in range(tries):
        try:
            return call(*args)
        except requests.HTTPError as error:
            status = error.response.status_code if error.response is not None else None
            if status == 404:
                return None
            if status not in (429, 500, 502, 503, 504) or attempt == tries - 1:
                raise
        except requests.ConnectionError:
            if attempt == tries - 1:
                raise
        time.sleep(2 ** attempt)
    return None


def sample_entries(client, rank_limit: int = RANK_LIMIT, size: int = SIZE, seed: int = 0) -> list[int]:
    """Manager ids from randomly chosen standings pages of the overall top `rank_limit` (kept in memory only)."""
    pages = random.Random(seed).sample(range(1, rank_limit // PAGE + 1), max(1, size // PAGE))
    entries = []
    for page in sorted(pages):
        data = _get(client.classic_league_standings, OVERALL_LEAGUE, page)
        entries += [r["entry"] for r in (data or {}).get("standings", {}).get("results", [])]
        time.sleep(PAUSE)
    return entries[:size]


def picks_for(client, entries: list[int], gameweek: int) -> list[dict]:
    """Each manager's picks for `gameweek` (multipliers and chip), without identifying fields."""
    out = []
    for entry in entries:
        data = _get(client.entry_picks, entry, gameweek)
        if data and data.get("picks"):
            out.append({"multipliers": {int(p["element"]): int(p["multiplier"]) for p in data["picks"]},
                        "chip": data.get("active_chip")})
        time.sleep(PAUSE)
    return out


def effective_ownership(picks: list[dict]) -> dict:
    """EO and plain ownership per player, in percent, plus chips used."""
    managers = len(picks)
    eo, owned, chips = Counter(), Counter(), Counter()
    for manager in picks:
        for element, multiplier in manager["multipliers"].items():
            eo[element] += multiplier
            owned[element] += 1
        if manager["chip"]:
            chips[manager["chip"]] += 1
    return {"managers": managers,
            "eo": {int(k): round(100 * v / managers, 1) for k, v in eo.items()} if managers else {},
            "owned": {int(k): round(100 * v / managers, 1) for k, v in owned.items()} if managers else {},
            "chips": dict(chips)}


def compare(estimate: dict[int, float], actual: dict[int, float], min_eo: float = VALIDATION_MIN_EO) -> dict:
    """Mean and largest absolute error of an EO estimate, over players with actual EO >= min_eo."""
    players = [p for p, value in actual.items() if value >= min_eo]
    errors = {p: abs(estimate.get(p, 0.0) - actual[p]) for p in players}
    worst = max(errors, key=errors.get) if errors else None
    return {"players": len(players), "mae": round(float(np.mean(list(errors.values()))), 2) if errors else None,
            "max_error": round(errors[worst], 1) if worst is not None else None, "worst_player": worst}


def cache_path(gameweek: int, size: int = SIZE) -> Path:
    return Path(CACHE_DIR) / f"gw{gameweek}-top{RANK_LIMIT // 1000}k-sample{size}.json"


def field(client, gameweek: int, size: int = SIZE, seed: int = 0) -> dict:
    """The field's EO for one gameweek, cached on disk (totals only)."""
    path = cache_path(gameweek, size)
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    _store(gameweek, size, effective_ownership(picks_for(client, sample_entries(client, RANK_LIMIT, size, seed), gameweek)))
    return json.loads(path.read_text(encoding="utf-8"))


def _store(gameweek: int, size: int, result: dict) -> None:
    """Cache one gameweek's field totals (no manager ids)."""
    path = cache_path(gameweek, size)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"gameweek": gameweek, "rank_limit": RANK_LIMIT, **result,
                                "eo": {str(k): v for k, v in result["eo"].items()},
                                "owned": {str(k): v for k, v in result["owned"].items()}}, indent=1), encoding="utf-8")


def record(conn, client, season: str, gameweek: int, now, size: int = SIZE, seed: int = 0, log=print) -> dict:
    """Sample the field's picks for `gameweek` and store the totals, unless already recorded or too early."""
    from datetime import timedelta

    from fpl_nexus.advisor.gameweeks import LATEST_COMPLETED

    if conn.execute("select 1 from field_samples where season = %s and gameweek = %s", (season, gameweek)).fetchone():
        return {"gameweek": gameweek, "recorded": False, "reason": "already recorded"}
    deadline = conn.execute("select deadline_time from gameweeks where season = %s and id = %s",
                            (season, gameweek)).fetchone()
    if deadline is None or now < deadline[0] + timedelta(hours=RECORD_DELAY_HOURS):
        return {"gameweek": gameweek, "recorded": False, "reason": "too soon after the deadline"}
    picks = picks_for(client, sample_entries(client, RANK_LIMIT, size, seed), gameweek)
    if not picks:
        return {"gameweek": gameweek, "recorded": False, "reason": "no picks returned"}
    totals, captained = effective_ownership(picks), captain_share(picks)
    codes = dict(conn.execute("select id, code from players where season = %s", (season,)).fetchall())
    after = conn.execute(LATEST_COMPLETED, (season,)).fetchone()[0]
    conn.execute("""insert into field_samples (season, gameweek, sampled_at, rank_limit, sample_size, managers,
                        standings_after, chips) values (%s, %s, %s, %s, %s, %s, %s, %s)""",
                 (season, gameweek, now, RANK_LIMIT, size, totals["managers"], after, json.dumps(totals["chips"])))
    conn.cursor().executemany(
        """insert into field_eo (season, gameweek, sampled_at, player_id, player_code, eo, owned, captained)
           values (%s, %s, %s, %s, %s, %s, %s, %s)""",
        [(season, gameweek, now, element, codes.get(element), eo, totals["owned"].get(element, 0.0),
          captained.get(element, 0.0)) for element, eo in totals["eo"].items()])
    _store(gameweek, size, totals)
    log(f"  [field] GW{gameweek}: {totals['managers']} managers, {len(totals['eo'])} players recorded")
    return {"gameweek": gameweek, "recorded": True, "managers": totals["managers"], "players": len(totals["eo"])}


def validate(client, gameweek: int, size: int = SIZE, seed: int = 0) -> dict:
    """Estimate `gameweek`'s EO from the same managers' picks a week earlier; score it.

    The verdict is the EO rule. Plain ownership, the captaincy share of the
    error and the largest misses are reported beside it as diagnostics.
    """
    entries = sample_entries(client, RANK_LIMIT, size, seed)
    before = effective_ownership(picks_for(client, entries, gameweek - 1))
    now = effective_ownership(picks_for(client, entries, gameweek))
    for week, result in ((gameweek - 1, before), (gameweek, now)):
        _store(week, size, result)
    return {"gameweek": gameweek, "managers": now["managers"], **score(before, now)}


def score(before: dict, now: dict) -> dict:
    """The pre-registered EO verdict plus diagnostics, from two weeks of field totals."""
    eo_before, eo_now = ({int(k): float(v) for k, v in side["eo"].items()} for side in (before, now))
    own_before, own_now = ({int(k): float(v) for k, v in side["owned"].items()} for side in (before, now))
    result = compare(eo_before, eo_now)
    captain = {p: (eo_now.get(p, 0.0) - own_now.get(p, 0.0)) - (eo_before.get(p, 0.0) - own_before.get(p, 0.0))
               for p in eo_now if eo_now[p] >= VALIDATION_MIN_EO}
    misses = sorted(((p, eo_before.get(p, 0.0), eo_now[p]) for p in eo_now if eo_now[p] >= VALIDATION_MIN_EO),
                    key=lambda item: -abs(item[2] - item[1]))
    return {**result, "passed": result["mae"] is not None and result["mae"] <= VALIDATION_MAE,
            "rule": f"mean absolute error <= {VALIDATION_MAE} points over players with actual EO >= {VALIDATION_MIN_EO}%",
            "diagnostics": {
                "ownership_mae": compare(own_before, own_now)["mae"],
                "captaincy_mae": round(float(np.mean([abs(v) for v in captain.values()])), 2) if captain else None,
                "chips_before": before.get("chips", {}), "chips_now": now.get("chips", {}),
                "largest_misses": [{"player": p, "estimate": round(b, 1), "actual": round(a, 1)} for p, b, a in misses[:8]]}}


def league_rivals(conn, season: str, team_id: int) -> dict[int, list[int]]:
    """Per classic league whose stored standings include the manager, the rivals' entry ids."""
    out = {}
    leagues = conn.execute("""select league_id from manager_leagues
                              where team_id = %s and season = %s and league_type = 'classic'""",
                           (team_id, season)).fetchall()
    for (league_id,) in leagues:
        rows = conn.execute("select entry_team_id, rank from league_standings where season = %s and league_id = %s",
                            (season, league_id)).fetchall()
        mine = next((rank for entry, rank in rows if entry == team_id), None)
        if mine is None:
            continue
        rivals = [entry for entry, rank in rows
                  if entry != team_id and (len(rows) <= LEAGUE_FULL or abs(rank - mine) <= LEAGUE_WINDOW)]
        if rivals:
            out[int(league_id)] = rivals
    return out


def captain_share(picks: list[dict]) -> dict[int, float]:
    """Percent of managers captaining each player (multiplier 2 or 3)."""
    managers = len(picks)
    counts = Counter(e for m in picks for e, multiplier in m["multipliers"].items() if multiplier >= 2)
    return {int(e): round(100 * n / managers, 1) for e, n in counts.items()} if managers else {}


def league_eo(conn, client, season: str, gameweek: int) -> dict[int, int]:
    """Store each qualifying league's rival EO for `gameweek`; returns rivals counted per league."""
    from .context import get_team_id

    codes = dict(conn.execute("select id, code from players where season = %s", (season,)).fetchall())
    done = {}
    for league_id, rivals in league_rivals(conn, season, get_team_id(conn)).items():
        picks = picks_for(client, rivals, gameweek)
        if not picks:
            continue
        result, captains = effective_ownership(picks), captain_share(picks)
        conn.execute("delete from league_rival_eo where season = %s and league_id = %s and gameweek = %s",
                     (season, league_id, gameweek))
        for element, eo in result["eo"].items():
            if element in codes:
                conn.execute(
                    """insert into league_rival_eo (season, league_id, gameweek, player_code, eo, owned, captained, rivals)
                       values (%s, %s, %s, %s, %s, %s, %s, %s)""",
                    (season, league_id, gameweek, codes[element], eo, result["owned"][element],
                     captains.get(element, 0.0), result["managers"]))
        done[league_id] = result["managers"]
    return done


def rank_odds(points: np.ndarray, ids: list[int], lineup: dict[int, int], eo: dict[int, float]) -> dict:
    """A lineup's simulated points against the field's EO-weighted points.

    `points` is (players, sims) for the players `ids`; `lineup` maps player id to
    the lineup's multiplier (1 starter, 2 captain); `eo` is percent.
    """
    index = {pid: i for i, pid in enumerate(ids)}
    own = sum(multiplier * points[index[pid]] for pid, multiplier in lineup.items() if pid in index)
    field_points = sum(eo.get(pid, 0.0) / 100 * points[i] for pid, i in index.items())
    difference = own - field_points
    mean = points.mean(axis=1)
    exposure = {pid: round((lineup.get(pid, 0) - eo.get(pid, 0.0) / 100) * mean[i], 2)
                for pid, i in index.items() if lineup.get(pid, 0) or eo.get(pid, 0.0) >= 5}
    return {"own_mean": round(float(np.mean(own)), 2), "field_mean": round(float(np.mean(field_points)), 2),
            "beat_field": round(float((difference > 0).mean()), 3),
            "difference_p10": round(float(np.percentile(difference, 10)), 1),
            "difference_p90": round(float(np.percentile(difference, 90)), 1),
            "exposure": dict(sorted(exposure.items(), key=lambda item: item[1]))}


def odds_for_brief(conn, eo: dict[int, float], sims: int = 10_000) -> dict:
    """Rank odds for the latest saved brief's XI and captain."""
    from fpl_nexus.simulate.report import live

    row = conn.execute("select gameweek, brief from gameweek_briefs order by generated_at desc limit 1").fetchone()
    if row is None:
        return {"error": "No saved brief."}
    gameweek, brief = row
    champion = brief.get("steps", {}).get("champion", {})
    starters = [int(p["player_id"]) for p in champion.get("starters", [])]
    captain = (champion.get("captain") or {}).get("player_id")
    lineup = {pid: (2 if pid == captain else 1) for pid in starters}
    result = live(conn, sims=sims)
    if result.get("target") != gameweek:
        return {"error": f"The brief is for GW{gameweek}; the open deadline is GW{result.get('target')}."}
    ids = [int(v) for v in result["table"]["player_id"]]
    names = dict(zip(ids, result["table"]["name"]))
    odds = rank_odds(result["points"], ids, lineup, eo)
    exposure = odds.pop("exposure")
    owned = set(lineup)
    threats = sorted(((pid, value) for pid, value in exposure.items() if pid not in owned), key=lambda item: item[1])
    return {"gameweek": gameweek, **odds,
            "biggest_risks": [{"player": names.get(pid, pid), "eo": eo.get(pid), "points_at_risk": -value}
                              for pid, value in threats[:5]],
            "biggest_edges": [{"player": names.get(pid, pid), "eo": eo.get(pid, 0.0), "multiplier": lineup[pid],
                               "points_edge": value}
                              for pid, value in sorted(exposure.items(), key=lambda item: -item[1]) if pid in owned][:5]}


def main() -> None:
    parser = argparse.ArgumentParser(description="Effective ownership in the top 10k and rank odds.")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("sample", "validate"):
        command = sub.add_parser(name)
        command.add_argument("--gameweek", type=int, required=True)
        command.add_argument("--size", type=int, default=SIZE)
    record_parser = sub.add_parser("record")
    record_parser.add_argument("--gameweek", type=int, help="default: the last deadline that has passed")
    league = sub.add_parser("league")
    league.add_argument("--gameweek", type=int, help="default: the last deadline")
    odds = sub.add_parser("odds")
    odds.add_argument("--from-gameweek", type=int, help="field picks to use (default: the last deadline)")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    from fpl_nexus.api.fpl_client import FPLClient

    client = FPLClient()
    if args.command == "validate":
        result = validate(client, args.gameweek, args.size)
        print(json.dumps(result, indent=2))
        from fpl_nexus.db.connection import get_connection
        from fpl_nexus.evaluate.experiments import record as log_experiment

        with get_connection() as conn:
            log_experiment(conn, f"Top-10k EO for GW{args.gameweek} from the previous deadline's picks (D3)",
                   f"MAE {result['mae']} over {result['players']} players (bound {VALIDATION_MAE})",
                   "Passed" if result["passed"] else "Failed", detail=result)
            conn.commit()
        return
    if args.command == "sample":
        result = field(client, args.gameweek, args.size)
        print(json.dumps({k: result[k] for k in ("gameweek", "managers", "chips")}, indent=2))
        return
    from fpl_nexus.config import current_season
    from fpl_nexus.db.connection import get_connection

    with get_connection() as conn:
        if args.command == "record":
            from datetime import UTC, datetime

            season, now = current_season(), datetime.now(UTC)
            gameweek = args.gameweek or conn.execute(
                "select max(id) from gameweeks where season = %s and deadline_time < now()", (season,)).fetchone()[0]
            result = record(conn, client, season, gameweek, now)
            conn.commit()
            print(json.dumps(result))
            return
        if args.command == "league":
            season = current_season()
            gameweek = args.gameweek or conn.execute(
                "select max(id) from gameweeks where season = %s and deadline_time < now()", (season,)).fetchone()[0]
            done = league_eo(conn, client, season, gameweek)
            conn.commit()
            print(f"  [league EO] GW{gameweek}: {sum(done.values())} rivals in {len(done)} league(s)")
            return
        last = args.from_gameweek or conn.execute(
            "select max(id) from gameweeks where season = %s and deadline_time < now()", (current_season(),)).fetchone()[0]
        sampled = field(client, last)
        eo = {int(k): float(v) for k, v in sampled["eo"].items()}
        print(json.dumps({"field_from_gameweek": last, "managers": sampled["managers"],
                          **odds_for_brief(conn, eo)}, indent=2, default=str))


if __name__ == "__main__":
    main()
