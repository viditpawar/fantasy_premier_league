"""What the world's best managers own and captain: a weekly benchmark.

Squad picks become public at each deadline. For the top managers of the
overall league this records ownership, captaincy and active chips for one
gameweek, cached on disk so a gameweek is fetched once. Players most of the
elite own but few managers overall do are "elite-backed differentials":
picks with expert support that still separate a manager from his rank peers.

This is a reporting signal for the player dossier, not a model input: it has
not been validated as a predictor.
"""

import json
import time
from collections import Counter
from pathlib import Path

OVERALL_LEAGUE = 314
DEFAULT_SIZE = 50
CACHE_DIR = Path("data/elite")
# Elite-backed differential: at least this share of the elite, at most this
# share of all managers.
ELITE_SHARE = 50.0
FIELD_SHARE = 25.0


def elite_snapshot(client, gameweek: int, size: int = DEFAULT_SIZE, cache_dir: Path = CACHE_DIR, pause: float = 0.15) -> dict:
    """Ownership, captaincy and chips among the top ``size`` managers."""
    cache = Path(cache_dir) / f"gw{gameweek}-top{size}.json"
    if cache.exists():
        return json.loads(cache.read_text(encoding="utf-8"))
    entries, page = [], 1
    while len(entries) < size:
        results = client.classic_league_standings(OVERALL_LEAGUE, page)["standings"]["results"]
        if not results:
            break
        entries += [r["entry"] for r in results]
        page += 1
    owned, captained, chips = Counter(), Counter(), Counter()
    transfers, hits, managers = [], [], 0
    for entry in entries[:size]:
        picks = client.entry_picks(entry, gameweek)
        managers += 1
        for pick in picks["picks"]:
            owned[pick["element"]] += 1
            if pick["is_captain"]:
                captained[pick["element"]] += 1
        if picks.get("active_chip"):
            chips[picks["active_chip"]] += 1
        history = picks.get("entry_history") or {}
        transfers.append(history.get("event_transfers", 0))
        hits.append(history.get("event_transfers_cost", 0))
        time.sleep(pause)
    snapshot = {
        "gameweek": gameweek,
        "managers": managers,
        "ownership": {str(k): round(100 * v / managers, 1) for k, v in owned.items()},
        "captaincy": {str(k): round(100 * v / managers, 1) for k, v in captained.items()},
        "chips": dict(chips),
        "mean_transfers": round(sum(transfers) / managers, 2) if managers else None,
        "mean_hit_points": round(sum(hits) / managers, 2) if managers else None,
    }
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(snapshot, indent=2), encoding="utf-8")
    return snapshot


def elite_backed(snapshot: dict, field_ownership: dict[int, float], owned: set[int]) -> list[int]:
    """Players most of the elite own but few managers do, not already owned."""
    return sorted(
        (
            int(pid)
            for pid, share in snapshot.get("ownership", {}).items()
            if share >= ELITE_SHARE
            and (field_ownership.get(int(pid)) or 100.0) <= FIELD_SHARE
            and int(pid) not in owned
        ),
        key=lambda pid: -snapshot["ownership"][str(pid)],
    )
