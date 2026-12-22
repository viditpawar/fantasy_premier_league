"""Refresh the website's conditional comparison from the last locked public squad."""

import json
from datetime import UTC, datetime

from fpl_nexus.advisor.context import build_context, get_team_id
from fpl_nexus.advisor.rules import MAX_FREE_TRANSFERS
from fpl_nexus.agents.transfer_policy import compare, public_comparison
from fpl_nexus.api.fpl_client import FPLClient
from fpl_nexus.config import current_season
from fpl_nexus.db.connection import get_connection


def locked_state(client, team, season, target, boot, now):
    history = client.entry_history(team)
    events = sorted(history["current"], key=lambda row: row["event"])
    if not events or events[-1]["event"] != target - 1 or events[0]["event"] != 1:
        return None
    if [row["event"] for row in events] != list(range(1, target)):
        return None
    chips = {c["event"]: c["name"] for c in history["chips"]}
    permanent = [row for row in events if chips.get(row["event"]) != "freehit"]
    if not permanent:
        return None
    locked = permanent[-1]
    picks = client.entry_picks(team, locked["event"])["picks"]
    costs = {}
    for move in sorted(client.entry_transfers(team), key=lambda row: row["time"]):
        if move["event"] < target and chips.get(move["event"]) != "freehit":
            costs[move["element_in"]] = move["element_in_cost"]
    players = {p["id"]: p for p in boot["elements"]}
    squad = []
    for pick in picks:
        p = players[pick["element"]]
        price = p["now_cost"]
        paid = costs.get(p["id"], price - p["cost_change_start"])
        squad.append(
            {
                "element": p["id"],
                "position": pick["position"],
                "selling_price": min(price, paid + max(0, price - paid) // 2),
            }
        )
    free = 1
    for row in events[1:]:
        if chips.get(row["event"]) not in {"freehit", "wildcard"}:
            free = min(MAX_FREE_TRANSFERS, 1 + max(0, free - row["event_transfers"]))
    available = [
        c["name"]
        for c in boot["chips"]
        if c["start_event"] <= target <= c["stop_event"]
        and not any(
            c["start_event"] <= gw <= c["stop_event"] and name == c["name"]
            for gw, name in chips.items()
        )
        and not (c["name"] == "freehit" and chips.get(target - 1) == "freehit")
    ]
    return {
        "team_id": team,
        "season": season,
        "for_gameweek": target,
        "captured_at": now.isoformat(),
        "picks": squad,
        "transfers": {"bank": locked["bank"], "limit": free, "made": 0},
        "free_transfers_confirmed": False,
        "active_chip": None,
        "available_chips": available,
    }


def main():
    now, season, client = datetime.now(UTC), current_season(), FPLClient()
    boot = client.bootstrap_static()
    event = next((e for e in boot["events"] if e["is_next"]), None)
    if not event or datetime.fromisoformat(event["deadline_time"]) <= now:
        return
    target = event["id"]
    with get_connection() as conn:
        team = get_team_id(conn)
        state = locked_state(client, team, season, target, boot, now)
        if not state:
            return
        previous = conn.execute(
            "select brief->>'strategy' from gameweek_briefs where season=%s "
            "order by gameweek desc, generated_at desc limit 1",
            (season,),
        ).fetchone()
        if previous and previous[0]:
            state["strategy"] = previous[0]
        players = []
        ctx = build_context(
            conn, state, now=now, players_out=players, published_only=True
        )
        if ctx["for_gameweek"] != target or not ctx["data_fresh"]:
            return
        result = compare(ctx, state, players)
        if not result.get("scenarios"):
            return
        payload = public_comparison(result)
        conn.execute(
            """insert into web_transfer_previews(season,gameweek,deadline,generated_at,comparison)
                        select %s,%s,%s,%s,%s where clock_timestamp() < %s::timestamptz
                        on conflict(season,gameweek) do update set deadline=excluded.deadline,
                        generated_at=excluded.generated_at,comparison=excluded.comparison
                        where web_transfer_previews.generated_at < excluded.generated_at""",
            (
                season,
                target,
                event["deadline_time"],
                now,
                json.dumps(payload),
                event["deadline_time"],
            ),
        )
        print(f"Refreshed conditional transfer comparison for GW{target}.")


if __name__ == "__main__":
    main()
