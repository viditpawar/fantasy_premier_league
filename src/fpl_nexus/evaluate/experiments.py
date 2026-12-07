"""One append-only experiment log (`experiment_log`): every test and its verdict.

The free-stack stand-in for an experiment tracker. Each entry keeps what was
tried, the result, the decision, and the commit that ran it. Nothing here
updates or deletes an entry: a later run that changes a decision is a new
entry. The human-readable table stays in docs/model-evaluation.md
("Experiment record"); `backfill` copies its rows in once, and fixed-rule runs
record themselves.

    python -m fpl_nexus.evaluate.experiments list
    python -m fpl_nexus.evaluate.experiments backfill    # the rows of docs/model-evaluation.md, once each
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from datetime import UTC, date, datetime
from pathlib import Path

DOC = Path("docs/model-evaluation.md")
YEAR = 2026
MONTHS = {"Dec": 12, "Nov": 11}


def commit(short: bool = True) -> str | None:
    try:
        flags = ["--short"] if short else []
        return subprocess.run(["git", "rev-parse", *flags, "HEAD"], capture_output=True, text=True,
                              check=True).stdout.strip() or None
    except (OSError, subprocess.CalledProcessError):
        return None


def record(conn, name: str, result: str, decision: str, *, tuned_on: str | None = None, run_on: date | None = None,
           detail: dict | None = None, source: str = "run") -> bool:
    """Append one entry; an identical (date, name, result) entry is not written twice. Returns whether it was new."""
    run_on = run_on or datetime.now(UTC).date()
    seen = conn.execute("select 1 from experiment_log where run_on = %s and name = %s and result = %s",
                        (run_on, name, result)).fetchone()
    if seen:
        return False
    conn.execute(
        """insert into experiment_log (run_on, name, tuned_on, result, decision, detail, commit_sha, source)
           values (%s, %s, %s, %s, %s, %s, %s, %s)""",
        (run_on, name, tuned_on, result, decision, json.dumps(detail) if detail is not None else None, commit(), source))
    return True


def doc_rows(text: str) -> list[dict]:
    """Rows of the "Experiment record" table: date, experiment, tuned on, result, decision."""
    section = text.split("## Experiment record", 1)[-1].split("\n## ", 1)[0]
    rows = []
    for line in section.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) != 5 or cells[0] in ("Date", "---") or set(cells[0]) <= {"-"}:
            continue
        match = re.fullmatch(r"(\d{1,2}) (\w{3})", cells[0])
        if not match or match.group(2) not in MONTHS:
            continue
        rows.append({"run_on": date(YEAR, MONTHS[match.group(2)], int(match.group(1))), "name": cells[1],
                     "tuned_on": None if cells[2] in ("–", "-", "") else cells[2], "result": cells[3],
                     "decision": cells[4]})
    return rows


def backfill(conn, text: str) -> int:
    return sum(record(conn, r["name"], r["result"], r["decision"], tuned_on=r["tuned_on"], run_on=r["run_on"],
                      source="docs/model-evaluation.md") for r in doc_rows(text))


def main() -> None:
    parser = argparse.ArgumentParser(description="The append-only experiment log.")
    parser.add_argument("command", choices=["list", "backfill"])
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    from fpl_nexus.db.connection import get_connection

    with get_connection() as conn:
        if args.command == "backfill":
            print(f"  [experiments] {backfill(conn, DOC.read_text(encoding='utf-8'))} new entries")
            conn.commit()
            return
        for run_on, name, result, decision in conn.execute(
                "select run_on, name, result, decision from experiment_log order by run_on, id").fetchall():
            print(f"{run_on}  {name}: {result} -> {decision}")


if __name__ == "__main__":
    main()
