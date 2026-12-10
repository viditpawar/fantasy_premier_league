"""Is the deadline price window open? Standard library only, so a scheduled job can ask before installing anything.

    PYTHONPATH=src python -m fpl_nexus.ingest.deadline_gate

Prints the answer and, under GitHub Actions, writes ``price_window=true|false``
to ``$GITHUB_OUTPUT``. The window starts a little before the collector's own
two-hour rule (models.prices.MAX_LEAD) so that a run GitHub starts early or
late is not skipped; the collector still applies the exact rule itself. If FPL
cannot be reached the answer is ``true``: the collector then decides.
"""

from __future__ import annotations

import json
import os
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path

URL = "https://fantasy.premierleague.com/api/bootstrap-static/"
EARLY = timedelta(hours=2, minutes=20)


def next_deadline(events: list[dict], now: datetime) -> datetime | None:
    times = [datetime.fromisoformat(e["deadline_time"]) for e in events if e.get("deadline_time")]
    return min((t for t in times if t > now), default=None)


def in_window(deadline: datetime | None, now: datetime) -> bool:
    return deadline is not None and deadline - EARLY <= now < deadline


def main() -> None:
    now = datetime.now(UTC)
    try:
        request = urllib.request.Request(URL, headers={"User-Agent": "fpl-nexus/0.1"})
        with urllib.request.urlopen(request, timeout=30) as response:
            deadline = next_deadline(json.load(response)["events"], now)
        answer = in_window(deadline, now)
        print(f"Next deadline {deadline.isoformat() if deadline else 'none'}; price window open: {answer}.")
    except Exception as exc:  # noqa: BLE001 - an unreachable API must not skip a capture
        answer = True
        print(f"FPL unreachable ({exc}); letting the collector decide.")
    if output := os.environ.get("GITHUB_OUTPUT"):
        with Path(output).open("a", encoding="utf-8") as stream:
            stream.write(f"price_window={'true' if answer else 'false'}\n")


if __name__ == "__main__":
    main()
