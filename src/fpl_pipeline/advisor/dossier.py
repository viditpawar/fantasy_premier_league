"""Per-player due diligence behind every buy, sell and armband decision.

For each player the report gathers status and checked news; season and
recent minutes, points, xG and xA; yellow cards against the ban thresholds;
penalty and set-piece order; club form and league position; the coming
fixtures with dates; price and transfer trends; ownership; the model's
prediction against FPL's own expected points; and the evidence check. It
then lists flags that must be addressed before advice is given.

Run after building the state (and team news):
    python -m fpl_pipeline.advisor.dossier --state current-state.json --news team-news.json
Add --players "Barry,Isak" to include extra names.
"""

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

from .elite import DEFAULT_SIZE, elite_backed, elite_snapshot

ELITE_LABEL = DEFAULT_SIZE

# FPL bans: five yellows before GW19 (one match), ten before GW32 (two).
YELLOW_THRESHOLDS = ((5, 19, 1), (10, 32, 2))
LOW_P60 = 0.7
HARD_RUN = 3.75  # average fixture difficulty over the horizon
MODEL_GAP = 2.0  # model vs FPL expected points for the coming gameweek


def season_stats(conn, season: str) -> dict[int, dict]:
    rows = conn.execute(
        """
        select player_code, count(*) filter (where minutes > 0), count(*) filter (where minutes >= 60),
            coalesce(sum(minutes), 0), coalesce(sum(total_points), 0), coalesce(sum(goals_scored), 0),
            coalesce(sum(assists), 0), coalesce(sum(expected_goals), 0), coalesce(sum(expected_assists), 0),
            coalesce(sum(yellow_cards), 0), coalesce(sum(red_cards), 0), coalesce(sum(bonus), 0),
            coalesce(sum(clean_sheets), 0)
        from player_gameweek_stats where season = %s group by player_code
        """,
        (season,),
    ).fetchall()
    keys = ("apps", "starts_60", "minutes", "points", "goals", "assists", "xg", "xa", "yellows", "reds", "bonus", "clean_sheets")
    return {
        code: {k: (round(float(v), 2) if k in ("xg", "xa") else int(v)) for k, v in zip(keys, values)}
        for code, *values in rows
    }


def league_table(conn, season: str) -> dict[int, dict]:
    table = {}
    for home, away, hs, as_ in conn.execute(
        "select team_h, team_a, team_h_score, team_a_score from fixtures where season = %s"
        " and (finished or finished_provisional) and team_h_score is not null",
        (season,),
    ).fetchall():
        for team, f, a in ((home, hs, as_), (away, as_, hs)):
            row = table.setdefault(team, {"played": 0, "points": 0, "gd": 0})
            row["played"] += 1
            row["points"] += 3 if f > a else 1 if f == a else 0
            row["gd"] += f - a
    order = sorted(table, key=lambda t: (-table[t]["points"], -table[t]["gd"]))
    for rank, team in enumerate(order, 1):
        table[team]["position"] = rank
    return table


def yellow_risk(yellows: int, target: int) -> str | None:
    for limit, deadline, matches in YELLOW_THRESHOLDS:
        if target <= deadline and yellows == limit - 1:
            return f"{yellows} yellows: one more before GW{deadline} brings a {matches}-match ban"
    return None


def dossier(
    player: dict, stats: dict, table: dict, live: dict, target: int, horizon: list[int], elite: dict | None = None
) -> dict:
    profile = player.get("performance") or {}
    predicted = profile.get("predicted_points") or {}
    preds = [round(predicted.get(str(gw), predicted.get(gw, 0.0)), 2) for gw in horizon]
    fixtures = [
        {
            "gameweek": f["gameweek"],
            "opponent": f.get("opponent"),
            "venue": "H" if f.get("was_home") else "A",
            "difficulty": f.get("difficulty"),
            "kickoff": str(f.get("kickoff_time"))[:16],
        }
        for f in player.get("upcoming_fixtures", [])
        if f["gameweek"] in horizon
    ]
    recent = [
        {"gw": r["gameweek"], "min": r["minutes"], "pts": r["total_points"],
         "xgi": round(float(r.get("expected_goals") or 0) + float(r.get("expected_assists") or 0), 2)}
        for r in sorted(player.get("recent_form", []), key=lambda r: r["gameweek"], reverse=True)[:6]
    ]
    s = stats.get(player["player_code"], {})
    club = table.get(player["team_id"], {})
    evidence = player.get("evidence") or {}
    flags = []
    if player.get("status") != "a" or (player.get("chance_of_playing_next_round") or 100) < 100:
        flags.append(f"availability: status {player.get('status')}, {player.get('news') or 'no FPL news'}")
    if player.get("news_override"):
        o = player["news_override"]
        flags.append(f"team news: {o['status']} ({o['availability']}) {o['detail']}")
    risk = yellow_risk(s.get("yellows", 0), target)
    if risk:
        flags.append(f"suspension risk: {risk}")
    if profile.get("p60") is not None and profile["p60"] < LOW_P60:
        flags.append(f"minutes: {round(profile['p60'] * 100)}% chance of 60+ minutes")
    if not evidence.get("supported", True):
        flags.append("evidence: prediction not supported by recent returns on a struggling club")
    elif evidence.get("over_predicted"):
        flags.append("evidence: prediction well above recent returns")
    if evidence.get("club_poor_form"):
        form = player.get("club_form") or {}
        flags.append(f"club form: {form.get('results')} ({form.get('ppg')} points per game)")
    difficulties = [f["difficulty"] for f in fixtures if f["difficulty"]]
    if difficulties and sum(difficulties) / len(difficulties) >= HARD_RUN:
        flags.append(f"fixtures: hard run (average difficulty {sum(difficulties) / len(difficulties):.1f})")
    if len({f['gameweek'] for f in fixtures}) < len(horizon):
        flags.append("fixtures: a blank gameweek in the horizon")
    ep = live.get("ep_next")
    if ep is not None and preds and abs(float(ep) - preds[0]) >= MODEL_GAP:
        flags.append(f"model check: FPL expects {ep} next gameweek against the model's {preds[0]}")
    if live.get("cost_change_event", 0) < 0:
        flags.append(f"price: fell {live['cost_change_event'] / 10:.1f}m this gameweek")
    return {
        "player": player["player"],
        "team": player.get("team"),
        "position": player["position"],
        "price": player["now_cost"] / 10,
        "selling_price": player["selling_price"] / 10 if player.get("selling_price") else None,
        "ownership": player.get("ownership"),
        "status": player.get("status"),
        "news": player.get("news") or None,
        "season": s,
        "recent": recent,
        "p60": profile.get("p60"),
        "predicted": preds,
        "fpl_expected_next": ep,
        "set_pieces": {
            "penalties": live.get("penalties_order"),
            "corners": live.get("corners_and_indirect_freekicks_order"),
            "free_kicks": live.get("direct_freekicks_order"),
        },
        "price_trend": {
            "change_this_gw": (live.get("cost_change_event") or 0) / 10,
            "net_transfers_this_gw": (live.get("transfers_in_event") or 0) - (live.get("transfers_out_event") or 0),
        },
        "club": {"position": club.get("position"), "points": club.get("points"), "form": player.get("club_form")},
        "fixtures": fixtures,
        "evidence": evidence,
        "elite": {
            "gameweek": elite.get("gameweek"),
            "ownership": elite.get("ownership", {}).get(str(player["player_id"]), 0.0),
            "captaincy": elite.get("captaincy", {}).get(str(player["player_id"]), 0.0),
        } if elite else None,
        "flags": flags,
    }


def render(rows: list[dict]) -> str:
    out = []
    for d in rows:
        s, club, form = d["season"], d["club"], d["club"].get("form") or {}
        sp = d["set_pieces"]
        duties = ", ".join(
            f"{k} #{v}" for k, v in sp.items() if v
        ) or "none"
        out += [
            f"## {d['player']} ({d['team']}, {d['position']}, £{d['price']:.1f}m, {d['ownership']}% owned)",
            (
                f"- Season: {s.get('apps', 0)} apps ({s.get('starts_60', 0)} of 60+ min), {s.get('minutes', 0)} min, "
                f"{s.get('points', 0)} pts, {s.get('goals', 0)}G {s.get('assists', 0)}A, xG {s.get('xg', 0)} xA {s.get('xa', 0)}, "
                f"{s.get('yellows', 0)} yellows, {s.get('reds', 0)} reds, {s.get('bonus', 0)} bonus"
            ),
            "- Last 6: " + ", ".join(f"GW{r['gw']} {r['min']}' {r['pts']}pts xGI {r['xgi']}" for r in d["recent"]),
            (
                f"- Club: {club.get('position')}th, {club.get('points')} pts; last 6 {form.get('results')} "
                f"({form.get('ppg')} ppg, {form.get('goals_for')}-{form.get('goals_against')})"
            ),
            "- Fixtures: " + ", ".join(
                f"GW{f['gameweek']} {f['opponent']} ({f['venue']}) d{f['difficulty']} {f['kickoff']}" for f in d["fixtures"]
            ),
            f"- Model: {d['predicted']} (60+ min chance {d['p60']}); FPL expects {d['fpl_expected_next']} next",
            (
                f"- Set pieces: {duties}. Price change this GW {d['price_trend']['change_this_gw']:+.1f}m, "
                f"net transfers {d['price_trend']['net_transfers_this_gw']:+,}"
            ),
            (
                f"- Top {ELITE_LABEL} managers (GW{d['elite']['gameweek']}): {d['elite']['ownership']}% own, "
                f"{d['elite']['captaincy']}% captain"
                if d.get("elite")
                else "- Top managers: not available"
            ),
            "- FLAGS: " + ("; ".join(d["flags"]) if d["flags"] else "none"),
            "",
        ]
    return "\n".join(out)


def main() -> None:
    from fpl_pipeline.api.fpl_client import FPLClient
    from fpl_pipeline.db.connection import get_connection

    from .context import build_context

    parser = argparse.ArgumentParser(description="Per-player due diligence report.")
    parser.add_argument("--state", required=True, metavar="FILE")
    parser.add_argument("--news", metavar="FILE")
    parser.add_argument("--players", default="", help="Extra comma-separated web names to include.")
    parser.add_argument("--json", metavar="FILE", help="Also write the dossiers as JSON.")
    args = parser.parse_args()
    state = json.loads(Path(args.state).read_text(encoding="utf-8-sig"))
    news = None
    if args.news:
        raw = json.loads(Path(args.news).read_text(encoding="utf-8-sig"))
        news = raw.get("players") if isinstance(raw, dict) else raw
    everyone: list[dict] = []
    with get_connection() as conn:
        context = build_context(conn, state, news=news, players_out=everyone)
        stats = season_stats(conn, context["season"])
        table = league_table(conn, context["season"])
    client = FPLClient()
    bootstrap = client.bootstrap_static()
    live = {e["id"]: e for e in bootstrap["elements"]}
    # The latest gameweek whose deadline has passed has public squad picks.
    now = datetime.now(UTC)
    started = [e["id"] for e in bootstrap["events"] if datetime.fromisoformat(e["deadline_time"]) <= now]
    elite = None
    if started:
        try:
            elite = elite_snapshot(client, max(started))
        except Exception as exc:  # noqa: BLE001 - the benchmark is optional
            print(f"Top-manager benchmark unavailable: {exc}", file=sys.stderr)
    target = context["for_gameweek"]
    horizon = list(range(target, target + context["decision"]["horizon"]))
    by_id = {p["player_id"]: p for p in everyone}
    for p in context["squad"]:
        by_id[p["player_id"]] = p
    wanted = [p["player_id"] for p in context["squad"]]
    for plan in context["decision"].get("squad_plans", {}).get("plans", []):
        wanted += [d["player_id"] for d in plan.get("incoming", [])]
    names = {n.strip() for n in args.players.split(",") if n.strip()}
    wanted += [p["player_id"] for p in everyone if p["player"] in names]
    backed = []
    if elite:
        field = {p["player_id"]: p.get("ownership") for p in everyone}
        backed = [pid for pid in elite_backed(elite, field, {p["player_id"] for p in context["squad"]}) if pid in by_id]
        wanted += backed
    seen, rows = set(), []
    for player_id in wanted:
        if player_id in seen:
            continue
        seen.add(player_id)
        rows.append(dossier(by_id[player_id], stats, table, live.get(player_id, {}), target, horizon, elite))
    sys.stdout.reconfigure(encoding="utf-8")
    if elite:
        print(
            f"# Top {elite['managers']} managers, GW{elite['gameweek']}: chips {elite['chips'] or 'none'}, "
            f"mean transfers {elite['mean_transfers']}, mean hit points {elite['mean_hit_points']}"
        )
        listed = ", ".join(
            f"{by_id[pid]['player']} ({elite['ownership'][str(pid)]}% of top, {by_id[pid].get('ownership')}% overall)"
            for pid in backed
        )
        print(f"Elite-backed differentials you do not own: {listed or 'none'}\n")
    print(render(rows))
    if args.json:
        Path(args.json).write_text(json.dumps(rows, indent=2, ensure_ascii=False, default=str), encoding="utf-8")


if __name__ == "__main__":
    main()
