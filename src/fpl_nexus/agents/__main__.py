"""Command line for the gameweek brief.

    python -m fpl_nexus.agents brief --state current-state.json            # print the brief
    python -m fpl_nexus.agents brief --state current-state.json --save     # also store it for the website
    python -m fpl_nexus.agents brief --state current-state.json --critique # add a model's critique (opinion only)
    python -m fpl_nexus.agents brief --state current-state.json --sensitivity  # what-ifs for every starter (~3 min)
    python -m fpl_nexus.agents brief --state current-state.json --debate       # a two-sided model debate (opinion only)

The brief is advice. Nothing here logs in to FPL or makes a transfer.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

CRITIQUE_SYSTEM = (
    "You review a Fantasy Premier League recommendation produced by a tested model and rule checks. "
    "Use only the data given; do not invent statistics or news. Point out risks or inconsistencies the checks "
    "may have missed, and say plainly if you see none. At most six short bullet points. You cannot change the "
    "recommendation; your note is shown beside it as opinion."
)


def render(brief: dict) -> str:
    lines = [f"GW{brief.get('gameweek')} brief ({brief['status'].upper()}), generated {brief['generated_at'][:16]} UTC",
             brief.get("headline", "")]
    champ = brief["steps"].get("champion", {})
    if champ.get("starters"):
        xi = ", ".join(p["player"] + (" (C)" if champ.get("captain") and p["player_id"] == champ["captain"]["player_id"]
                                      else " (V)" if champ.get("vice_captain")
                                      and p["player_id"] == champ["vice_captain"]["player_id"] else "")
                       for p in champ["starters"])
        lines.append(f"XI {champ['formation']}: {xi}")
        lines.append("Bench: " + ", ".join(p["player"] for p in champ["bench"]))
        if champ.get("captain_note"):
            lines.append(champ["captain_note"])
        for swap in champ.get("close_calls", []):
            lines.append(f"Close call: {swap['starter']} vs {swap['reserve']} ({swap['gap']:+.2f} for the starter).")
        for option in champ.get("alternatives", []):
            moves = ", ".join(f"{m['player_out']} → {m['player_in']}" for m in option["moves"])
            lines.append(f"Alternative: {moves} ({option['next_gameweek_gain']:+.2f} this GW, "
                         f"{option['horizon_gain']:+.2f} over the transfer horizon).")
    for name, s in brief["steps"].items():
        lines.append(f"- {name}: {s['status']}. {s['summary']}")
        if name == "transfer_policy":
            for row in s.get("scenarios", []):
                date = f"Free Hit GW{row['free_hit']}" if row["free_hit"] else "ordinary schedule"
                lines.append(f"    {date}, {row['policy']}: {row['expected_net']:.2f} expected net points.")
        for flag in s.get("flags", []) + s.get("failures", []) + s.get("warnings", []):
            lines.append(f"    · {flag}")
    if brief.get("critique"):
        lines.append(f"\nCritique ({brief['critique']['model']}, opinion only):\n{brief['critique']['text']}")
    for side, title in (("against", "Debate, the case against"), ("for", "Debate, the answer")):
        part = (brief.get("debate") or {}).get(side)
        if part:
            lines.append(f"\n{title} ({part['model']}, opinion only):\n{part['text']}")
    return "\n".join(lines)


def _compact(brief: dict) -> dict:
    """The brief as the models see it: the decision, the starters and every check."""
    compact = {k: brief[k] for k in ("gameweek", "headline", "status", "to_check") if k in brief}
    champ = brief["steps"].get("champion", {})
    compact["recommendation"] = {k: champ.get(k) for k in ("action", "moves", "next_gameweek_gain", "horizon",
                                                           "horizon_gain", "formation", "captain_note", "close_calls",
                                                           "captain", "vice_captain", "chips", "alternatives")}
    compact["starters"] = [{k: p[k] for k in ("player", "team", "position", "predicted")} for p in champ.get("starters", [])]
    compact["checks"] = {name: {"status": s["status"], "summary": s["summary"],
                                "flags": s.get("flags", []) + s.get("failures", []) + s.get("warnings", [])}
                         for name, s in brief["steps"].items() if name != "champion"}
    starts = {p["player"]: p["p_start"] for p in brief["steps"].get("minutes", {}).get("players", [])}
    for p in compact["starters"]:
        p["start_chance"] = starts.get(p["player"])
    return compact


def critique(brief: dict) -> dict | None:
    from fpl_nexus.news import llm

    text = f"{CRITIQUE_SYSTEM}\n\nBrief (JSON):\n{json.dumps(_compact(brief), default=str)}"
    try:
        return {"model": llm.CODEX_MODEL, "text": llm.codex_text(text)}
    except llm.ModelUnavailable:
        try:
            return {"model": llm.CHAT_MODEL, "text": llm.chat_text(CRITIQUE_SYSTEM, text)}
        except llm.ModelUnavailable:
            return None


DEBATE_AGAINST = (
    "You are one side of a debate about a Fantasy Premier League recommendation produced by a tested model and "
    "rule checks. Make the strongest honest case AGAINST it, using only the data given; invent no statistics or "
    "news. At most five numbered points, each citing the figures it rests on."
)
DEBATE_FOR = (
    "You are the other side of the debate. Answer each numbered point of the case against, using only the data "
    "given; invent nothing. Concede any point the data supports. End with one line: which points should change "
    "the decision, if any. Neither side can change the recommendation; both are shown as opinion."
)


def _opinion(system: str, text: str) -> tuple[str, str] | None:
    from fpl_nexus.news import llm

    try:
        return llm.CODEX_MODEL, llm.codex_text(f"{system}\n\n{text}")
    except llm.ModelUnavailable:
        try:
            return llm.CHAT_MODEL, llm.chat_text(system, text)
        except llm.ModelUnavailable:
            return None


def debate(brief: dict) -> dict | None:
    """Two rounds on the same data: the case against the recommendation, then the answer to it."""
    data = json.dumps(_compact(brief), default=str)
    against = _opinion(DEBATE_AGAINST, f"Brief (JSON):\n{data}")
    if against is None:
        return None
    answer = _opinion(DEBATE_FOR, f"Brief (JSON):\n{data}\n\nCase against:\n{against[1]}")
    return {"against": {"model": against[0], "text": against[1]},
            "for": None if answer is None else {"model": answer[0], "text": answer[1]}}


def main() -> None:
    parser = argparse.ArgumentParser(description="FPL Nexus gameweek brief.")
    sub = parser.add_subparsers(dest="command", required=True)
    brief_cmd = sub.add_parser("brief", help="run every check and print the gameweek brief")
    brief_cmd.add_argument("--state", metavar="FILE", help="confirmed current-squad JSON (see the README)")
    brief_cmd.add_argument("--hold-reason", help="reviewed reason to roll instead of the model transfer")
    brief_cmd.add_argument("--save", action="store_true", help="store the brief for the website")
    brief_cmd.add_argument("--critique", action="store_true", help="add a model's critique (opinion only)")
    brief_cmd.add_argument("--json", action="store_true", help="print the brief as JSON")
    brief_cmd.add_argument("--debate", action="store_true",
                           help="add a two-sided model debate about the recommendation (opinion only)")
    brief_cmd.add_argument("--sensitivity", action="store_true",
                           help="run every starter through the injury and rotation what-ifs")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    import os

    from fpl_nexus.agents.brief import build_brief, save
    from fpl_nexus.db.connection import get_connection

    state = json.loads(Path(args.state).read_text(encoding="utf-8-sig")) if args.state else None
    run_id = os.environ.get("FPL_PIPELINE_RUN_ID")
    with get_connection() as conn:
        brief = build_brief(conn, state, sensitivity=args.sensitivity, published_only=bool(run_id),
                            hold_reason=args.hold_reason)
        if args.critique and brief.get("gameweek"):
            brief["critique"] = critique(brief)
        if args.debate and brief.get("gameweek"):
            brief["debate"] = debate(brief)
        if args.save and run_id:
            if brief.get("state_verified"):
                brief["decision_state"] = state
            conn.execute(
                "insert into pipeline_brief_drafts values (%s, %s) on conflict (run_id) do update set brief = excluded.brief",
                (run_id, json.dumps(brief, default=str)))
            conn.commit()
            print("  [brief] draft saved for pipeline verification")
            return
        if args.save and brief.get("gameweek"):
            save(conn, brief)
            print("  [brief] saved")
    print(json.dumps(brief, indent=2, default=str) if args.json else render(brief))


if __name__ == "__main__":
    main()
