"""Player profiles: similar players (cluster analysis) and unusual finishing (anomaly detection).

The blueprint's analysis list (section 06) includes both. They are reports,
not model inputs. The rules and the historical checks were fixed in
docs/nexus-roadmap.md ("Similar players and unusual finishing") before any run.

- **Similar players:** each player with MIN_MINUTES or more, described per 90
  minutes by numbers that fit his position (points left out), standardised
  within position. k-means groups (k from 3 to 6 by silhouette score) and each
  player's five nearest neighbours.
- **Unusual finishing:** goals against expected goals, and FPL assists against
  expected assists times FPL's league-wide assists per expected assist
  (about 1.39 in 2023-26: FPL also credits rebounds, deflections and won
  penalties); flagged when the gap is at least GAP and a Poisson tail
  probability is below TAIL. Clubs: goals scored and conceded against expected.

    python -m fpl_nexus.models.profiles check      # the historical checks (2023-24 to 2025-26)
    python -m fpl_nexus.models.profiles show       # this season's flags and groups
    python -m fpl_nexus.models.profiles publish    # store them for the website
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

MIN_MINUTES = 450
NEIGHBOURS = 5
K_RANGE = range(3, 7)
GAP = 2.0
TAIL = 0.01
CHECK_SEASONS = ("2023-24", "2024-25", "2025-26")
HALF = 19
POSITIONS = {1: "GKP", 2: "DEF", 3: "MID", 4: "FWD"}
FEATURES = {
    "GKP": ("saves", "xgc", "bps"),
    "DEF": ("xg", "xa", "defcon", "xgc", "bps"),
    "MID": ("xg", "xa", "threat", "creativity", "defcon", "bps"),
    "FWD": ("xg", "xa", "threat", "creativity", "defcon", "bps"),
}
WORDS = {"xg": "shots on goal", "xa": "chance creation", "threat": "box threat", "creativity": "creativity",
         "defcon": "defensive work", "xgc": "chances conceded", "bps": "bonus points", "saves": "shot-stopping"}
COLUMNS = ("player_code", "element_type", "minutes", "goals", "assists", "xg", "xa", "threat", "creativity",
           "bps", "saves", "xgc", "defcon", "points", "value")


# --- Loading -----------------------------------------------------------------------------------------------

def load_totals(conn, season: str, first: int = 1, last: int = 99) -> list[dict]:
    """Per player, sums over gameweeks first..last (defensive contributions stay None where never reported)."""
    rows = conn.execute(
        """select s.player_code, max(p.element_type), sum(s.minutes), sum(s.goals_scored), sum(s.assists),
                  sum(s.expected_goals), sum(s.expected_assists), sum(s.threat), sum(s.creativity), sum(s.bps),
                  sum(s.saves), sum(s.expected_goals_conceded), sum(s.defensive_contribution), sum(s.total_points),
                  (array_agg(s.value order by s.gameweek desc))[1]
           from player_gameweek_stats s
           join players p on p.season = s.season and p.code = s.player_code
           where s.season = %s and s.gameweek between %s and %s
           group by s.player_code""", (season, first, last)).fetchall()
    out = []
    for row in rows:
        item = dict(zip(COLUMNS, row))
        if int(item["element_type"]) not in POSITIONS:      # 2024-25 assistant managers
            continue
        for key in COLUMNS[2:]:
            item[key] = None if item[key] is None else float(item[key])
        item["player_code"], item["position"] = int(item["player_code"]), POSITIONS[int(item["element_type"])]
        out.append(item)
    return out


def club_matches(conn, season: str) -> list[tuple]:
    """(team, goals for, goals against, xG for, xG against) per finished match with expected goals."""
    fixtures = conn.execute(
        """select id, team_h, team_a, team_h_score, team_a_score from fixtures
           where season = %s and finished and team_h_score is not null""", (season,)).fetchall()
    xg = {(fixture, bool(home)): float(total) for fixture, home, total in conn.execute(
        """select fixture_id, was_home, sum(expected_goals) from player_gameweek_stats
           where season = %s and fixture_id is not null and was_home is not null and expected_goals is not null
           group by fixture_id, was_home""", (season,)).fetchall()}
    out = []
    for fixture, home, away, home_goals, away_goals in fixtures:
        if (fixture, True) in xg and (fixture, False) in xg:
            out.append((home, home_goals, away_goals, xg[(fixture, True)], xg[(fixture, False)]))
            out.append((away, away_goals, home_goals, xg[(fixture, False)], xg[(fixture, True)]))
    return out


# --- Similar players ---------------------------------------------------------------------------------------

def feature_matrix(players: list[dict], position: str) -> tuple[np.ndarray, tuple[str, ...]]:
    """Per-90 numbers, standardised; features never reported for this group (defcon before 2025-26) are dropped."""
    names = tuple(f for f in FEATURES[position] if any(p[f] is not None for p in players))
    X = np.array([[(p[f] or 0.0) * 90 / p["minutes"] for f in names] for p in players], float)
    spread = X.std(axis=0)
    spread[spread < 1e-9] = 1.0
    return (X - X.mean(axis=0)) / spread, names


def nearest(X: np.ndarray, k: int = NEIGHBOURS) -> np.ndarray:
    """Indices of each row's k nearest other rows (Euclidean), nearest first."""
    distance = ((X[:, None, :] - X[None, :, :]) ** 2).sum(axis=2)
    np.fill_diagonal(distance, np.inf)
    return np.argsort(distance, axis=1)[:, :k]


def label(centre: np.ndarray, names: tuple[str, ...]) -> str:
    order = np.argsort(-centre)
    top = [names[i] for i in order[:2] if centre[i] > 0.5]
    if top:
        return "High " + " and ".join(WORDS[f] for f in top)
    return "Low involvement" if centre.max() < -0.3 else "All-round"


def groups(X: np.ndarray, names: tuple[str, ...], seed: int = 0) -> tuple[np.ndarray, list[str], float]:
    """k-means with k chosen by silhouette score; a label per group from its centre."""
    from sklearn.cluster import KMeans
    from sklearn.metrics import silhouette_score

    best = None
    for k in K_RANGE:
        if len(X) <= k:
            break
        model = KMeans(n_clusters=k, n_init=10, random_state=seed).fit(X)
        score = silhouette_score(X, model.labels_)
        if best is None or score > best[0]:
            best = (score, model)
    if best is None:
        return np.zeros(len(X), int), ["All-round"], 0.0
    score, model = best
    return model.labels_, [label(c, names) for c in model.cluster_centers_], float(score)


def similar_players(players: list[dict]) -> dict[int, dict]:
    """Per player (MIN_MINUTES+): group, group label and five nearest neighbours, within position."""
    out, silhouettes = {}, {}
    for position in FEATURES:
        pool = [p for p in players if p["position"] == position and (p["minutes"] or 0) >= MIN_MINUTES]
        if len(pool) <= NEIGHBOURS:
            continue
        X, names = feature_matrix(pool, position)
        labels, words, silhouettes[position] = groups(X, names)
        near = nearest(X)
        for i, player in enumerate(pool):
            out[player["player_code"]] = {"group": int(labels[i]), "group_label": words[labels[i]],
                                          "similar": [pool[j]["player_code"] for j in near[i]]}
    return {"players": out, "silhouette": {k: round(v, 3) for k, v in silhouettes.items()}}


# --- Unusual finishing -------------------------------------------------------------------------------------

def tail(actual: float, expected: float) -> float:
    """Poisson probability of a gap at least this large in the observed direction."""
    from scipy.stats import poisson

    if expected <= 0:
        return 1.0
    return float(poisson.sf(actual - 1, expected) if actual >= expected else poisson.cdf(actual, expected))


def flag(actual: float, expected: float | None) -> tuple[str | None, float | None]:
    if expected is None:
        return None, None
    probability = tail(actual, expected)
    if abs(actual - expected) >= GAP and probability < TAIL:
        return ("above" if actual > expected else "below"), probability
    return None, probability


def assist_scale(conn) -> float:
    """FPL assists per expected assist over the check seasons (FPL also credits rebounds, deflections and won penalties)."""
    assists, expected = conn.execute(
        "select sum(assists), sum(expected_assists) from player_gameweek_stats where season = any(%s)",
        (list(CHECK_SEASONS),)).fetchone()
    return float(assists) / float(expected) if expected else 1.0


def finishing(players: list[dict], scale: float = 1.0) -> dict[int, dict]:
    """Goals against xG, and FPL assists against xA times `scale` (expected FPL assists)."""
    out = {}
    for p in players:
        if not p["minutes"]:
            continue
        expected_assists = None if p["xa"] is None else p["xa"] * scale
        goals_flag, goals_tail = flag(p["goals"], p["xg"])
        assists_flag, assists_tail = flag(p["assists"], expected_assists)
        out[p["player_code"]] = {"goals": int(p["goals"]), "xg": p["xg"], "goals_tail": goals_tail, "goals_flag": goals_flag,
                                 "assists": int(p["assists"]), "xa": expected_assists, "assists_tail": assists_tail,
                                 "assists_flag": assists_flag}
    return out


def club_finishing(matches: list[tuple]) -> dict[int, dict]:
    clubs: dict[int, list] = {}
    for team, goals_for, goals_against, xg_for, xg_against in matches:
        clubs.setdefault(team, []).append((goals_for, goals_against, xg_for, xg_against))
    out = {}
    for team, rows in clubs.items():
        gf, ga, xf, xa = (float(sum(r[i] for r in rows)) for i in range(4))
        for_flag, for_tail = flag(gf, xf)
        against_flag, against_tail = flag(ga, xa)
        out[team] = {"matches": len(rows), "goals_for": int(gf), "xg_for": round(xf, 2), "for_tail": for_tail,
                     "for_flag": for_flag, "goals_against": int(ga), "xg_against": round(xa, 2),
                     "against_tail": against_tail, "against_flag": against_flag}
    return out


# --- Historical checks -------------------------------------------------------------------------------------

def similarity_check(first: list[dict], second: list[dict]) -> dict:
    """Second-half points-per-90 gap to the 5 stat neighbours against the 5 price neighbours (first-half profiles)."""
    later = {p["player_code"]: p for p in second if (p["minutes"] or 0) >= MIN_MINUTES}
    stat_gaps, price_gaps = [], []
    for position in FEATURES:
        pool = [p for p in first if p["position"] == position and (p["minutes"] or 0) >= MIN_MINUTES
                and p["player_code"] in later and p["value"] is not None]
        if len(pool) <= NEIGHBOURS:
            continue
        X, _ = feature_matrix(pool, position)
        future = np.array([later[p["player_code"]]["points"] * 90 / later[p["player_code"]]["minutes"] for p in pool])
        price = np.array([p["value"] for p in pool], float)
        by_price = np.argsort(np.abs(price[:, None] - price[None, :]) + np.diag(np.full(len(pool), np.inf)),
                              axis=1)[:, :NEIGHBOURS]
        for i, near in enumerate(nearest(X)):
            stat_gaps.append(np.abs(future[i] - future[near]).mean())
            price_gaps.append(np.abs(future[i] - future[by_price[i]]).mean())
    stat, price = float(np.mean(stat_gaps)), float(np.mean(price_gaps))
    return {"players": len(stat_gaps), "stat_gap": round(stat, 3), "price_gap": round(price, 3), "passed": stat < price}


def regression_check(first: list[dict], second: list[dict]) -> dict:
    """(Goals - xG) per 90 for first-half flagged players, first half against second half."""
    later = {p["player_code"]: p for p in second}
    out = {}
    for direction in ("above", "below"):
        flagged = [p for p in first if p["minutes"] and p["xg"] is not None and flag(p["goals"], p["xg"])[0] == direction]
        both = [p for p in flagged if (later.get(p["player_code"]) or {}).get("minutes") and later[p["player_code"]]["xg"] is not None]

        def per90(group, source):
            minutes = sum(source[p["player_code"]]["minutes"] for p in group)
            return sum(source[p["player_code"]]["goals"] - source[p["player_code"]]["xg"] for p in group) * 90 / minutes

        if not both:
            out[direction] = {"players": 0, "passed": False}
            continue
        early = per90(both, {p["player_code"]: p for p in first})
        late = per90(both, later)
        out[direction] = {"players": len(both), "first_half": round(early, 3), "second_half": round(late, 3),
                          "passed": late / early < 0.5}
    return out


def check(conn) -> dict:
    seasons = {}
    for season in CHECK_SEASONS:
        first, second = load_totals(conn, season, 1, HALF), load_totals(conn, season, HALF + 1, 38)
        seasons[season] = {"similar": similarity_check(first, second), "finishing": regression_check(first, second)}
    return {"seasons": seasons,
            "similar_passed": all(s["similar"]["passed"] for s in seasons.values()),
            "cooling_passed": all(s["finishing"]["above"]["passed"] for s in seasons.values()),
            "recovery_passed": all(s["finishing"]["below"]["passed"] for s in seasons.values())}


# --- Publishing --------------------------------------------------------------------------------------------

def current(conn, season: str) -> dict:
    players = load_totals(conn, season)
    scale = assist_scale(conn)
    return {"similar": similar_players(players), "finishing": finishing(players, scale), "assist_scale": round(scale, 3),
            "positions": {p["player_code"]: p["position"] for p in players},
            "minutes": {p["player_code"]: int(p["minutes"] or 0) for p in players},
            "clubs": club_finishing(club_matches(conn, season))}


def publish(conn, season: str, result: dict, verdicts: dict) -> int:
    similar = result["similar"]["players"]
    conn.execute("delete from player_profiles where season = %s", (season,))
    count = 0
    for code, item in result["finishing"].items():
        group = similar.get(code, {})
        conn.execute(
            """insert into player_profiles (season, player_code, position, minutes, group_id, group_label, similar_codes,
                   goals, expected_goals, goals_tail, goals_flag, assists, expected_assists, assists_tail, assists_flag)
               values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            (season, code, result["positions"][code], result["minutes"][code], group.get("group"), group.get("group_label"),
             group.get("similar"), item["goals"], item["xg"], item["goals_tail"], item["goals_flag"], item["assists"],
             item["xa"], item["assists_tail"], item["assists_flag"]))
        count += 1
    conn.execute("delete from club_finishing where season = %s", (season,))
    for team, item in result["clubs"].items():
        conn.execute(
            """insert into club_finishing (season, team_id, matches, goals_for, xg_for, for_tail, for_flag,
                   goals_against, xg_against, against_tail, against_flag)
               values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            (season, team, item["matches"], item["goals_for"], item["xg_for"], item["for_tail"], item["for_flag"],
             item["goals_against"], item["xg_against"], item["against_tail"], item["against_flag"]))
    conn.execute(
        """insert into analysis_checks (name, passed, detail, computed_at) values
               ('similar_players', %s, %s, now()), ('finishing_cooling', %s, %s, now()), ('finishing_recovery', %s, %s, now())
           on conflict (name) do update set passed = excluded.passed, detail = excluded.detail, computed_at = now()""",
        (verdicts["similar_passed"], json.dumps(verdicts["seasons"]), verdicts["cooling_passed"],
         json.dumps(verdicts["seasons"]), verdicts["recovery_passed"], json.dumps(verdicts["seasons"])))
    return count


REPORT = Path("data/models/profiles-check.json")


def main() -> None:
    parser = argparse.ArgumentParser(description="Similar players and unusual finishing (reports).")
    parser.add_argument("command", choices=["check", "show", "publish"])
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    from fpl_nexus.config import current_season
    from fpl_nexus.db.connection import get_connection

    season = current_season()
    with get_connection() as conn:
        if args.command == "check":
            verdicts = check(conn)
            REPORT.parent.mkdir(parents=True, exist_ok=True)
            REPORT.write_text(json.dumps({**verdicts, "computed_at": datetime.now(UTC).isoformat()}, indent=2),
                              encoding="utf-8")
            print(json.dumps(verdicts, indent=2))
            from fpl_nexus.evaluate.experiments import record

            gaps = {s: (v["similar"]["stat_gap"], v["similar"]["price_gap"]) for s, v in verdicts["seasons"].items()}
            record(conn, "Similar players: stat neighbours against price neighbours",
                   "; ".join(f"{s} {a} vs {b}" for s, (a, b) in gaps.items()),
                   "Passed" if verdicts["similar_passed"] else "Failed", detail=verdicts)
            record(conn, "Unusual finishing: do flagged gaps close?",
                   "; ".join(f"{s} {v['finishing']['above']['players']} flagged" for s, v in verdicts["seasons"].items()),
                   "Passed" if verdicts["cooling_passed"] else "Untested or failed: no forward label", detail=verdicts)
            conn.commit()
            return
        result = current(conn, season)
        if args.command == "publish":
            verdicts = json.loads(REPORT.read_text(encoding="utf-8")) if REPORT.exists() else check(conn)
            print(f"  [profiles] {publish(conn, season, result, verdicts)} players, {len(result['clubs'])} clubs")
            conn.commit()
            return
        names = dict(conn.execute("select code, web_name from players where season = %s", (season,)).fetchall())
        teams = dict(conn.execute("select id, short_name from teams where season = %s", (season,)).fetchall())
    flagged = {names.get(c, c): {k: v for k, v in item.items() if not k.endswith("_tail")}
               for c, item in result["finishing"].items() if item["goals_flag"] or item["assists_flag"]}
    print(json.dumps({"silhouette": result["similar"]["silhouette"], "assist_scale": result["assist_scale"],
                      "flagged_players": flagged,
                      "clubs": {teams.get(t, t): item for t, item in result["clubs"].items()
                                if item["for_flag"] or item["against_flag"]}}, indent=1, default=str))


if __name__ == "__main__":
    main()
