"""Install, check or remove the Supabase dispatcher for the hosted evidence collectors (dispatch.sql).

    python -m fpl_nexus.db.dispatch install --repo OWNER/NAME   # once; stores the path in Vault
    python -m fpl_nexus.db.dispatch status                      # recent requests and GitHub's answers
    python -m fpl_nexus.db.dispatch run hourly                  # one request now
    python -m fpl_nexus.db.dispatch remove                      # stop dispatching

The GitHub token is never handled here: it is the Vault secret
github_dispatch_token, created in the Supabase dashboard.
"""

import argparse
from importlib import resources

CRON_JOB = "fpl-evidence-dispatch"
SCHEDULE = "*/5 * * * *"
API_ROLES = ("anon", "authenticated", "service_role")


def sql() -> str:
    return resources.files("fpl_nexus.db").joinpath("dispatch.sql").read_text()


def lock_down(conn) -> None:
    """No API role may see or run fpl_ops, whatever default privileges the platform adds."""
    for role in API_ROLES:
        if conn.execute("select 1 from pg_roles where rolname = %s", (role,)).fetchone():
            conn.execute(f"REVOKE ALL ON SCHEMA fpl_ops FROM {role}")
            conn.execute(f"REVOKE ALL ON ALL TABLES IN SCHEMA fpl_ops FROM {role}")
            conn.execute(f"REVOKE ALL ON ALL FUNCTIONS IN SCHEMA fpl_ops FROM {role}")


def install(conn, repo: str | None) -> None:
    conn.execute("CREATE EXTENSION IF NOT EXISTS pg_cron WITH SCHEMA pg_catalog")
    conn.execute("CREATE EXTENSION IF NOT EXISTS pg_net WITH SCHEMA extensions")
    conn.execute(sql())
    lock_down(conn)
    stored = conn.execute("select id from vault.secrets where name = 'github_dispatch_repo'").fetchone()
    if repo:
        if stored:
            conn.execute("select vault.update_secret(%s, %s)", (stored[0], repo))
        else:
            conn.execute("select vault.create_secret(%s, 'github_dispatch_repo', 'owner/name of the GitHub repo')",
                         (repo,))
    elif not stored:
        raise SystemExit("Pass --repo OWNER/NAME the first time (stored in Vault, not in git).")
    conn.execute("select cron.schedule(%s, %s, 'select fpl_ops.tick()')", (CRON_JOB, SCHEDULE))


def status(conn, limit: int = 12) -> list[tuple]:
    return conn.execute(
        "select job, requested_at, status_code, coalesce(error_msg, note) from fpl_ops.recent_dispatches limit %s",
        (limit,)).fetchall()


def main() -> None:
    from fpl_nexus.db.connection import get_connection

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    add = sub.add_parser("install")
    add.add_argument("--repo", help="OWNER/NAME; needed the first time")
    sub.add_parser("status")
    once = sub.add_parser("run")
    once.add_argument("job", choices=["all", "prices", "overnight", "news", "hourly"])
    sub.add_parser("remove")
    args = parser.parse_args()
    with get_connection() as conn:
        if args.command == "install":
            install(conn, args.repo)
            print(f"Dispatcher installed: pg_cron job {CRON_JOB!r} runs fpl_ops.tick() {SCHEDULE}.")
        elif args.command == "run":
            print(f"Request {conn.execute('select fpl_ops.dispatch(%s)', (args.job,)).fetchone()[0]} queued.")
        elif args.command == "remove":
            if conn.execute("select 1 from cron.job where jobname = %s", (CRON_JOB,)).fetchone():
                conn.execute("select cron.unschedule(%s)", (CRON_JOB,))
            print("Dispatcher unscheduled (fpl_ops kept for the record).")
        else:
            for job, at, code, note in status(conn):
                print(f"{at:%a %d %b %H:%M} UTC  {job:<9} {code if code is not None else '-':<4} {note or ''}")
        conn.commit()


if __name__ == "__main__":
    main()
