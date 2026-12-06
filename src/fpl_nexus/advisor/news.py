"""Current team news, gathered by a second model and checked before use.

The points model ignores press conferences and line-ups, and FPL's own flags
lag behind them: a player dropped from a matchday squad stays "available".
This module validates a structured news file, then applies each accepted
item as an availability override. Overrides can only LOWER availability
compared with FPL's own status, so a mistaken "fit" claim can never make a
player look better. Every item must name a real player and club, cite an
http(s) source, and be recent.

Gathering is optional and external: ``python -m fpl_nexus.advisor.news``
asks the locally installed Codex CLI (ChatGPT with live web search) for news
about the squad and the leading candidates, and writes the file for review.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

STATUSES = {"fit", "doubt", "out", "suspended", "rotation", "no_news"}
# Default share of normal output when an item gives no explicit figure.
DEFAULT_AVAILABILITY = {"out": 0.0, "suspended": 0.0, "doubt": 0.5, "rotation": 0.6}
# Which gameweeks an item affects: until a return date, only the coming
# gameweek, or the whole horizon.
SCOPE = {"out": "until_return", "suspended": "until_return", "doubt": "next_gameweek", "rotation": "horizon"}
MAX_AGE_DAYS = 7

NEWS_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["players"],
    "properties": {
        "players": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": [
                    "player", "team", "status", "availability", "return_date",
                    "detail", "source", "published",
                ],
                "properties": {
                    "player": {"type": "string"},
                    "team": {"type": "string"},
                    "status": {"type": "string", "enum": sorted(STATUSES)},
                    "availability": {"type": ["number", "null"]},
                    "return_date": {"type": ["string", "null"]},
                    "detail": {"type": "string"},
                    "source": {"type": ["string", "null"]},
                    "published": {"type": ["string", "null"]},
                },
            },
        }
    },
}


def _iso_date(value) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def validate_news(entries, players: list[dict], now: datetime) -> dict:
    """Split raw items into applied overrides, informational items and rejections."""
    if not isinstance(entries, list):
        raise ValueError("Team news must be a list of player items.")  # noqa: TRY004 - unified input validation
    today = now.astimezone(UTC).date()
    by_key = {}
    for p in players:
        by_key.setdefault((p["player"], p.get("team")), []).append(p)
    applied, info, rejected = [], [], []
    for item in entries:
        if not isinstance(item, dict):
            rejected.append({"player": None, "reason": "not an object"})
            continue
        name, team, status = item.get("player"), item.get("team"), item.get("status")
        reason = None
        matches = by_key.get((name, team), [])
        published = _iso_date(item.get("published"))
        source = item.get("source")
        availability = item.get("availability")
        back = _iso_date(item.get("return_date"))
        if status not in STATUSES:
            reason = "unknown status"
        elif status == "no_news":
            continue
        elif len(matches) != 1:
            reason = "player and club do not identify exactly one player"
        elif not isinstance(source, str) or not source.startswith(("http://", "https://")):
            reason = "missing source URL"
        elif published is None or not (today - timedelta(days=MAX_AGE_DAYS) <= published <= today + timedelta(days=1)):
            reason = f"publication date missing or older than {MAX_AGE_DAYS} days"
        elif not isinstance(item.get("detail"), str) or not item["detail"].strip():
            reason = "missing detail"
        elif availability is not None and (
            isinstance(availability, bool) or not isinstance(availability, (int, float)) or not 0 <= availability <= 1
        ):
            reason = "availability must be between 0 and 1"
        elif item.get("return_date") is not None and (back is None or back < today - timedelta(days=1)):
            reason = "return date is not a current ISO date"
        if reason:
            rejected.append({"player": name, "team": team, "reason": reason})
            continue
        record = {
            "player_id": matches[0]["player_id"],
            "player": name,
            "team": team,
            "status": status,
            "detail": item["detail"].strip(),
            "source": source,
            "published": published.isoformat(),
        }
        if status == "fit":
            info.append(record)
            continue
        record.update(
            availability=float(DEFAULT_AVAILABILITY[status] if availability is None else availability),
            return_date=back.isoformat() if back else None,
            scope=SCOPE[status],
        )
        applied.append(record)
    return {"applied": applied, "info": info, "rejected": rejected}


def apply_news(players: list[dict], applied: list[dict], target: int) -> None:
    """Attach overrides; mark players unavailable when the coming week is lost."""
    by_id = {}
    for p in players:
        by_id.setdefault(p["player_id"], []).append(p)
    for item in applied:
        for p in by_id.get(item["player_id"], []):
            p["news_override"] = {
                **item,
                "gameweek": target,
                "fpl": {
                    "status": p["status"],
                    "chance_of_playing_next_round": p.get("chance_of_playing_next_round"),
                    "news": p.get("news"),
                },
            }
            if item["status"] in ("out", "suspended") and item["availability"] == 0 and not _returns_by(p, item, target):
                p["status"] = "s" if item["status"] == "suspended" else "i"
                p["chance_of_playing_next_round"] = 0
            elif item["status"] == "doubt" and p["status"] == "a":
                p["status"] = "d"
                p["chance_of_playing_next_round"] = min(
                    p.get("chance_of_playing_next_round") or 100, round(item["availability"] * 100)
                )


def _returns_by(player: dict, item: dict, target: int) -> bool:
    """Whether the stated return date comes before every target-week fixture."""
    back = _iso_date(item.get("return_date"))
    if back is None:
        return False
    week = [f for f in player.get("upcoming_fixtures", []) if f["gameweek"] == target]
    kickoffs = [_iso_date(str(f.get("kickoff_time"))) for f in week]
    return bool(week) and all(k is not None and k >= back for k in kickoffs)


def news_factor(player: dict, gameweek: int) -> float:
    """Share of normal output the news allows in one gameweek (1.0 = no effect)."""
    item = player.get("news_override")
    if not item:
        return 1.0
    factor = item["availability"]
    if item["scope"] == "horizon":
        return factor
    if item["scope"] == "next_gameweek":
        return factor if gameweek == item["gameweek"] else 1.0
    back = _iso_date(item.get("return_date"))
    if back is None:
        return factor
    week = [f for f in player.get("upcoming_fixtures", []) if f["gameweek"] == gameweek]
    kickoffs = [_iso_date(str(f.get("kickoff_time"))) for f in week]
    if not week or any(k is None for k in kickoffs):
        return factor
    return sum(1.0 if k >= back else factor for k in kickoffs) / len(week)


def scout_prompt(players: list[dict], today: date) -> str:
    listed = "\n".join(f"- {p['player']} ({p['team']})" for p in players)
    return (
        f"Today is {today.isoformat()}. Using live web search and ONLY sources published in the last "
        f"{MAX_AGE_DAYS} days, report current Premier League team news for each player below: injuries, "
        "suspensions, illness, being dropped or benched, rotation risk, manager quotes.\n"
        "Copy each player name and club code EXACTLY as written. Use status no_news when nothing current "
        "exists. Use out or suspended only for a player who will miss matches, with return_date (YYYY-MM-DD) "
        "when a date is reported. Use doubt for a fitness question about the next match, rotation for a lost "
        "or shared starting place, and fit when current news confirms he is available. availability is your "
        "estimate (0 to 1) of his normal output in the next match, or null. Cite the article URL and its "
        "publication date (YYYY-MM-DD) for every item except no_news. Never cite older articles.\n\n" + listed
    )


# The ChatGPT model Codex runs; override with FPL_CODEX_MODEL. Codex's own default can change.
CODEX_MODEL = os.environ.get("FPL_CODEX_MODEL", "gpt-6.2-astra")


def scout(players: list[dict], out_path: Path, today: date, timeout: int = 1500) -> dict:
    """Ask the Codex CLI for structured news about ``players``; write it for review."""
    codex = shutil.which("codex")
    if codex is None:
        raise ValueError("The Codex CLI is not installed; write the news file by hand instead.")
    with tempfile.TemporaryDirectory() as work:
        schema = Path(work) / "schema.json"
        schema.write_text(json.dumps(NEWS_SCHEMA), encoding="utf-8")
        result = Path(work) / "news.json"
        # The prompt goes through stdin: no shell quoting, and Codex sees EOF.
        subprocess.run(
            [
                codex, "exec", "--skip-git-repo-check", "--ephemeral", "-s", "read-only",
                "-m", CODEX_MODEL,
                "-C", work, "-c", 'web_search="live"', "--output-schema", str(schema),
                "-o", str(result), "-",
            ],
            input=scout_prompt(players, today),
            text=True,
            encoding="utf-8",
            capture_output=True,
            timeout=timeout,
            check=True,
        )
        data = json.loads(result.read_text(encoding="utf-8"))
    out_path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    return data


def scout_targets(context: dict, per_position: int = 6) -> list[dict]:
    """The squad, every player a plan buys, and the leading transfer candidates."""
    seen, targets = set(), []

    def add(player_id, name, team):
        if player_id not in seen and name and team:
            seen.add(player_id)
            targets.append({"player": name, "team": team})

    for p in context["squad"]:
        add(p["player_id"], p["player"], p["team"])
    for plan in context.get("decision", {}).get("squad_plans", {}).get("plans", []):
        for d in plan.get("incoming", []):
            add(d["player_id"], d["player"], d["team"])
    for pool in context.get("transfer_candidates", {}).values():
        for p in pool[:per_position]:
            add(p["player_id"], p["player"], p["team"])
    return targets


def main() -> None:
    from fpl_nexus.db.connection import get_connection

    from .context import build_context

    parser = argparse.ArgumentParser(description="Gather current team news with the Codex CLI for review.")
    parser.add_argument("--state", required=True, metavar="FILE", help="Confirmed current-state JSON.")
    parser.add_argument("--out", required=True, metavar="FILE", help="Where to write the news JSON.")
    args = parser.parse_args()
    state = json.loads(Path(args.state).read_text(encoding="utf-8-sig"))
    with get_connection() as conn:
        context = build_context(conn, state)
    targets = scout_targets(context)
    print(f"Asking Codex about {len(targets)} players; this can take 10-20 minutes.", file=sys.stderr)
    data = scout(targets, Path(args.out), datetime.now(UTC).date())
    print(f"Wrote {len(data.get('players', []))} items to {args.out}. Review them, then pass --news {args.out}.")


if __name__ == "__main__":
    main()
