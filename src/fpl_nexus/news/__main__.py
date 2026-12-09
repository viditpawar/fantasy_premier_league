"""Command line for FPL Nexus news.

    python -m fpl_nexus.news collect                    # RSS and FPL news (no model; runs in CI too)
    python -m fpl_nexus.news run                        # collect, extract and embed (local, with Ollama)
    python -m fpl_nexus.news signals --days 4           # combined availability signals with sources
    python -m fpl_nexus.news recheck                    # apply the current evidence rule to stored claims
    python -m fpl_nexus.news ask "Is Haaland fit?"      # answered by ChatGPT (Codex) if installed, with citations
    python -m fpl_nexus.news ask "..." --use local      # the same evidence, answered by the local model
"""

from __future__ import annotations

import argparse
import sys
from datetime import UTC, datetime, timedelta


def main() -> None:
    parser = argparse.ArgumentParser(description="FPL Nexus news intelligence.")
    sub = parser.add_subparsers(dest="command", required=True)
    collect_cmd = sub.add_parser("collect", help="collect RSS headlines and FPL's own news")
    collect_cmd.add_argument("--days", type=int, default=14, help="FPL news window in days")
    run_cmd = sub.add_parser("run", help="collect, then extract and embed with the local model")
    run_cmd.add_argument("--days", type=int, default=14)
    run_cmd.add_argument("--limit", type=int, default=150, help="most items to read per run")
    run_cmd.add_argument("--no-collect", action="store_true", help="process already collected news with local Ollama")
    run_cmd.add_argument("--no-embed", action="store_true", help="extract claims without refreshing search embeddings")
    run_cmd.add_argument("--start-ollama", action="store_true", help="start the installed local server if needed")
    signals_cmd = sub.add_parser("signals", help="combined availability signals")
    signals_cmd.add_argument("--days", type=int, default=4)
    sub.add_parser("recheck", help="apply the current evidence rule to stored claims")
    ask_cmd = sub.add_parser("ask", help="answer a question from stored evidence")
    ask_cmd.add_argument("question")
    ask_cmd.add_argument("--use", choices=("auto", "local", "codex"), default="auto",
                         help="auto: ChatGPT through Codex when installed (stronger reasoning), else the local model")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    from fpl_nexus.config import current_season
    from fpl_nexus.db.connection import get_connection
    from fpl_nexus.news import collect, extract, llm, retrieve

    season = current_season()
    with get_connection() as conn:
        if args.command == "collect" or (args.command == "run" and not args.no_collect):
            collect.collect(conn, season, datetime.now(UTC) - timedelta(days=args.days))
            conn.commit()
        if args.command == "run":
            with get_connection() as guard:
                if not guard.execute("select pg_try_advisory_xact_lock(1302614092, 5)").fetchone()[0]:
                    print("  [news] Another batch is processing the pending articles.")
                    return
                try:
                    with llm.local_server(args.start_ollama):
                        extracted = extract.extract(conn, season, limit=args.limit)
                        print(f"  [extract] {extracted}")
                        if not args.no_embed:
                            print(f"  [embed] {retrieve.embed_pending(conn, season)}")
                except llm.ModelUnavailable as exc:
                    raise SystemExit(str(exc)) from exc
            if extracted["failed"]:
                raise SystemExit("News extraction did not complete.")
            return
        if args.command == "recheck":
            print(f"  [recheck] {extract.recheck(conn, season)}")
            return
        if args.command == "signals":
            for s in extract.player_signals(conn, season, days=args.days):
                flag = " CONTRADICTION" if s["contradiction"] else ""
                back = f", back {s['expected_return']}" if s["expected_return"] else ""
                print(f"{s['name']:<16} {s['kind']:<10} {s['status']:<9} confidence {s['confidence']:.2f} "
                      f"({', '.join(s['sources'])}){back}{flag}")
                print(f"    \"{s['evidence'][0]['quote']}\"  {s['evidence'][0]['url']}")
            return
        if args.command == "ask":
            result = retrieve.ask(conn, season, args.question, use=args.use)
            print(f"({result.get('model', '')})")
            print(result["answer"])
            for removed in result["check"].get("removed", []):
                print(f"  removed: \"{removed['text']}\" ({removed['reason']})")
            if result.get("facts"):
                print("\nFPL facts:\n  " + "\n  ".join(result["facts"]))
            if result["sources"]:
                print("\nSources:")
                for s in result["sources"]:
                    when = f"{s['published_at']:%d %b %H:%M}" if s["published_at"] else "undated"
                    print(f"  [{s['n']}] {s['source']}, {when}: {s['title']}\n      {s['url']}")


if __name__ == "__main__":
    main()
