"""Sensitivity analysis: how injuries and rotation would change the decision.

The blueprint's analysis list (section 06) asks how injuries or rotation
affect decisions. Each starter in the recommended XI is put through three
what-ifs. Each one runs the champion's full decision again, with the player's
availability overridden the way checked team news would override it:

- **misses the week:** unavailable for the coming gameweek only;
- **out long-term:** unavailable across the planning horizon;
- **rotation risk:** 60% of his normal output across the horizon.

For each what-if the step reports whether the recommendation changes (moves,
captain, XI) and what it costs: the predicted points of the best response for
the coming gameweek against those of the recommended XI. It is advice about
advice: nothing here changes the saved recommendation, and the what-if items
never enter the news store.
"""

from __future__ import annotations

from datetime import datetime

SCENARIOS = {
    "misses_week": {"status": "doubt", "availability": 0.0, "label": "Misses the week"},
    "out_long": {"status": "out", "availability": 0.0, "label": "Out long-term"},
    "rotation": {"status": "rotation", "availability": 0.6, "label": "Rotation risk"},
}
# Marks what-if items; the advisor's news check needs a link, and this one is reserved and never resolves.
WHAT_IF_SOURCE = "https://what-if.invalid/scenario"


def item(player: dict, scenario: str, now: datetime) -> dict:
    spec = SCENARIOS[scenario]
    return {"player": player["player"], "team": player["team"], "status": spec["status"],
            "availability": spec["availability"], "source": WHAT_IF_SOURCE,
            "published": now.date().isoformat(), "detail": f"What-if scenario ({spec['label'].lower()}), not news."}


def xi_points(step: dict) -> float:
    """The coming gameweek's predicted points of a champion step's XI, captain counted twice."""
    total = sum(p.get("predicted") or 0.0 for p in step.get("starters", []))
    return round(total + ((step.get("captain") or {}).get("predicted") or 0.0), 2)


def _moves(step: dict) -> list[tuple[str, str]]:
    return [(m["player_out"], m["player_in"]) for m in step.get("moves", [])]


def _captain(step: dict) -> str | None:
    return (step.get("captain") or {}).get("player")


def _starters(step: dict) -> set[str]:
    return {p["player"] for p in step.get("starters", [])}


def differences(base: dict, other: dict) -> list[str]:
    """What the what-if changes in the recommendation, in words."""
    out = []
    if _moves(other) != _moves(base):
        out.append("; ".join(f"{a} → {b}" for a, b in _moves(other)) or "roll instead")
    if _captain(other) != _captain(base):
        out.append(f"captain {_captain(other)}")
    joined = sorted(_starters(other) - _starters(base))
    if joined:
        out.append("starts " + ", ".join(joined))
    return out


def what_if(conn, state: dict | None, base: dict, players: dict[int, dict], now: datetime,
            scenarios: tuple[str, ...] = tuple(SCENARIOS), log=None, only: set[int] | None = None) -> dict:
    """Every starter (or those in `only`, by player id) through every what-if; returns a brief step."""
    from fpl_nexus.advisor.context import build_context

    from .brief import champion, step

    base_points = xi_points(base)
    rows = []
    for starter in base.get("starters", []):
        if only is not None and starter["player_id"] not in only:
            continue
        for scenario in scenarios:
            context = build_context(conn, state, now=now, news=[item(starter, scenario, now)])
            if state is not None:
                context["free_transfers_confirmed"] = state.get("free_transfers_confirmed", True)
            news = context.get("team_news") or {}
            if not news.get("applied"):
                rows.append({"player": starter["player"], "scenario": scenario, "error": "override not applied",
                             "rejected": news.get("rejected")})
                continue
            result = champion(context, players)
            points = xi_points(result)
            rows.append({"player": starter["player"], "player_id": starter["player_id"], "scenario": scenario,
                         "label": SCENARIOS[scenario]["label"], "action": result["action"],
                         "moves": [{"player_out": m["player_out"], "player_in": m["player_in"]} for m in result["moves"]],
                         "captain": (result.get("captain") or {}).get("player"), "xi_points": points,
                         "loss": round(base_points - points, 2), "changes": differences(base, result),
                         "transfers_change": _moves(result) != _moves(base),
                         "captain_change": _captain(result) != _captain(base)})
            if log:
                log(f"    {starter['player']}: {SCENARIOS[scenario]['label'].lower()} -> "
                    f"{'; '.join(rows[-1]['changes']) or 'no change'} ({rows[-1]['loss']:+.2f})")
    done = [r for r in rows if "error" not in r]
    if not done:
        return step("error", "No what-if could be applied.", base_points=base_points, scenarios=rows)
    moved = sum(r["transfers_change"] for r in done)
    captain = sum(r["captain_change"] for r in done)
    worst = max(done, key=lambda r: r["loss"])
    summary = (f"{moved} of {len(done)} what-ifs change the transfers and {captain} the captain; in the rest a bench "
               f"player simply starts. Costliest: {worst['player']} {worst['label'].lower()} ({worst['loss']:.1f} "
               f"predicted points lost next gameweek after the best response).")
    status = "error" if len(done) < len(rows) else "ok"
    return step(status, summary, base_points=base_points, scenarios=rows)
