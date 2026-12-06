"""Command line for the gameweek brief.

    python -m fpl_nexus.agents brief --state current-state.json            # print the brief
    python -m fpl_nexus.agents brief --state current-state.json --save     # also store it for the website
    python -m fpl_nexus.agents brief --state current-state.json --critique # add a model's critique (opinion only)
    python -m fpl_nexus.agents brief --state current-state.json --sensitivity  # what-ifs for every starter (~3 min)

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
    for name, s in brief["steps"].items():
        lines.append(f"- {name}: {s['status']}. {s['summary']}")
        for flag in s.get("flags", []) + s.get("failures", []) + s.get("warnings", []):
            lines.append(f"    · {flag}")
    if brief.get("critique"):
        lines.append(f"\nCritique ({brief['critique']['model']}, opinion only):\n{brief['critique']['text']}")
    return "\n".join(lines)


def critique(brief: dict) -> dict | None:
    from fpl_nexus.news import llm

    compact = {k: brief[k] for k in ("gameweek", "headline", "status", "to_check") if k in brief}
    champ = brief["steps"].get("champion", {})
    compact["recommendation"] = {k: champ.get(k) for k in ("action", "moves", "horizon_gain", "formation",
                                                           "captain", "vice_captain", "chips", "alternatives")}
    compact["starters"] = [{k: p[k] for k in ("player", "team", "position", "predicted")} for p in champ.get("starters", [])]
    compact["checks"] = {name: {"status": s["status"], "summary": s["summary"],
                                "flags": s.get("flags", []) + s.get("failures", []) + s.get("warnings", [])}
                         for name, s in brief["steps"].items() if name != "champion"}
    starts = {p["player"]: p["p_start"] for p in brief["steps"].get("minutes", {}).get("players", [])}
    for p in compact["starters"]:
        p["start_chance"] = starts.get(p["player"])
    text = f"{CRITIQUE_SYSTEM}\n\nBrief (JSON):\n{json.dumps(compact, default=str)}"
    try:
        return {"model": llm.CODEX_MODEL, "text": llm.codex_text(text)}
    except llm.ModelUnavailable:
        try:
            return {"model": llm.CHAT_MODEL, "text": llm.chat_text(CRITIQUE_SYSTEM, text)}
        except llm.ModelUnavailable:
            return None


def main() -> None:
    parser = argparse.ArgumentParser(description="FPL Nexus gameweek brief.")
    sub = parser.add_subparsers(dest="command", required=True)
    brief_cmd = sub.add_parser("brief", help="run every check and print the gameweek brief")
    brief_cmd.add_argument("--state", metavar="FILE", help="confirmed current-squad JSON (see the README)")
    brief_cmd.add_argument("--save", action="store_true", help="store the brief for the website")
    brief_cmd.add_argument("--critique", action="store_true", help="add a model's critique (opinion only)")
    brief_cmd.add_argument("--json", action="store_true", help="print the brief as JSON")
    brief_cmd.add_argument("--sensitivity", action="store_true",
                           help="run every starter through the injury and rotation what-ifs")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    from fpl_nexus.agents.brief import build_brief, save
    from fpl_nexus.db.connection import get_connection

    state = json.loads(Path(args.state).read_text(encoding="utf-8-sig")) if args.state else None
    with get_connection() as conn:
        brief = build_brief(conn, state, sensitivity=args.sensitivity)
        if args.critique and brief.get("gameweek"):
            brief["critique"] = critique(brief)
        if args.save and brief.get("gameweek"):
            save(conn, brief)
            print("  [brief] saved")
    print(json.dumps(brief, indent=2, default=str) if args.json else render(brief))


if __name__ == "__main__":
    main()
