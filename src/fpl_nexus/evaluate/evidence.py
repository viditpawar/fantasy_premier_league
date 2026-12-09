"""Read-only scoreboard for the observations that qualify future evaluations."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime, timedelta

from fpl_nexus.evaluate import ablation, decision_ablation, prospective
from fpl_nexus.ingest.odds import strict_odds
from fpl_nexus.ingest.snapshots import OFFICIAL_PRICE_SOURCE
from fpl_nexus.models import joint_xi, prices

REQUIRED_TABLES = ("forecast_runs", "forecast_payloads", "pipeline_brief_drafts", "news_collection_runs",
                   "transfer_flow_batches", "price_outcomes")


def scoreboard(conn, season: str, now: datetime | None = None) -> dict:
    now = now or datetime.now(UTC)
    result = {"season": season, "as_of": now, "rows": []}

    def add(dataset, state, evidence):
        result["rows"].append({"dataset": dataset, "state": state, "evidence": evidence})

    missing = [name for name in REQUIRED_TABLES if conn.execute("select to_regclass(%s)", (f"public.{name}",)).fetchone()[0]
               is None]
    if missing:
        add("Warehouse schema", "missing", f"Missing tables {', '.join(missing)}.")
        return result

    deadlines = conn.execute(
        """select id,deadline_time from gameweeks where season=%s and deadline_time is not null
           order by deadline_time""", (season,)).fetchall()
    current = next(((week, due) for week, due in deadlines if due > now), None)
    result["open_deadline"] = current
    archives = conn.execute(
        """select source,count(*),count(distinct deadline_gw),max(recorded_at) from forecast_runs
           where season=%s group by source order by source""", (season,)).fetchall()
    archived = {name: {"runs": count, "weeks": weeks, "latest": last} for name, count, weeks, last in archives}
    result["forecast_archives"] = archived
    for name in ("learned", "fpl-ep", "match", "nexus", "ensemble", "simulation", joint_xi.SOURCE, "prices",
                 OFFICIAL_PRICE_SOURCE):
        item = archived.get(name)
        add(f"Archive {name}", "collecting" if item else "missing",
            f"Runs {item['runs']}, gameweeks {item['weeks']}." if item else "No immutable runs.")

    cases, exclusions = decision_ablation.load_cases(conn, season, include_pending=True)
    complete = [row["weeks"][0] for row in cases if row["results_complete"]]
    pending = [row["weeks"][0] for row in cases if not row["results_complete"]]
    preview_cases, preview_exclusions = decision_ablation.load_cases(conn, season, include_pending=True, preview=True)
    add("Forecast × optimizer", "collecting" if cases else "missing",
        f"{len(complete)}/{decision_ablation.MIN_WEEKS} matched completed weeks. "
        f"{len(pending)} matched weeks awaiting results. {len(preview_cases)} private previews pass input checks.")
    result["optimizer"] = {"complete": complete, "pending": pending, "excluded": exclusions,
                           "private_preview_excluded": preview_exclusions}

    news_exclusions = {}
    news_weeks = ablation.load_weeks(conn, season, news_exclusions)
    add("News-adjusted minutes", "collecting" if news_weeks else "missing",
        f"{len(news_weeks)}/{ablation.MIN_FIT_WEEKS + ablation.MIN_WEEKS} qualifying weeks for fitting and scoring.")
    result["news_excluded"] = news_exclusions
    completed = prospective.complete_weeks(conn, season)
    coverage, _ = prospective.archived_weeks(conn, season, completed, ("learned", *prospective.CHALLENGERS))
    blocks = {name: prospective.first_comparable_block(coverage, name) for name in prospective.CHALLENGERS}
    result["prospective_weeks"] = blocks
    add("Prospective forecast comparison", "collecting" if any(blocks.values()) else "missing",
        f"Comparable consecutive weeks out of {prospective.MIN_WEEKS} required. "
        + ", ".join(f"{name} {len(weeks)}" for name, weeks in blocks.items()) + ".")

    joint = joint_xi.check(conn, season)
    result["joint_xi"] = joint
    add("Joint starting XI", "collecting" if joint_xi.SOURCE in archived else "missing",
        f"{len(joint['weeks'])}/{joint['minimum']} gameweeks with paired starter labels.")

    old_deadlines = [(week, deadline) for week, deadline in deadlines if deadline <= now][-6:]
    endpoint_windows = [
        {"gameweek": week, "covered": bool(prices.endpoint(conn, season, week, deadline, deadline - prices.MAX_LEAD))}
        for week, deadline in old_deadlines
    ]
    result["price_endpoint_windows"] = endpoint_windows
    outcomes = conn.execute(
        """select count(*) from price_outcomes o join forecast_runs f on f.id=o.forecast_id
           where f.season=%s""", (season,)).fetchone()[0]
    covered = sum(w["covered"] for w in endpoint_windows)
    add("Weekly price forecast outcomes", "collecting" if covered else "missing",
        f"{covered}/{len(endpoint_windows)} recent deadlines have an eligible endpoint. {outcomes} weekly outcomes scored.")

    overnight = conn.execute(
        """with batches as (
             select gameweek,deadline_time,taken_at at time zone 'Europe/London' as observed
             from transfer_flow_batches where season=%s and taken_at >= %s and taken_at < %s
               and recorded_at < least(deadline_time,%s) and player_count > 0
           )
           select count(distinct m.observed::date) from batches m join batches e
             on e.gameweek=m.gameweek and e.deadline_time=m.deadline_time
             and e.observed::date=m.observed::date-1
           where m.observed::time >= time '05:00' and m.observed::time < time '10:00'
             and e.observed::time >= time '20:00'""",
        (season, now - timedelta(days=31), now, now)).fetchone()[0]
    add("Overnight price evidence", "collecting" if overnight else "missing",
        f"{overnight} matched UK evening/morning dates from the last 30 nights within the same transfer window.")

    eo_weeks, eo_latest = conn.execute("select count(distinct gameweek),max(sampled_at) from field_samples where season=%s",
                                        (season,)).fetchone()
    add("Post-deadline effective ownership", "collecting" if eo_weeks else "missing",
        f"{eo_weeks} sampled gameweeks. Latest {eo_latest.isoformat() if eo_latest else 'none'}.")
    rival_weeks = conn.execute(
        "select count(distinct gameweek) from league_rival_eo where season=%s", (season,)).fetchone()[0]
    add("Mini-league rival evidence", "collecting" if rival_weeks else "missing",
        f"{rival_weeks} gameweeks with post-deadline aggregate rival picks.")
    roles = conn.execute(
        """select count(distinct taken_at) from player_snapshots where season=%s and
           (penalties_order is not null or corners_and_indirect_freekicks_order is not null
            or direct_freekicks_order is not null)""", (season,)).fetchone()[0]
    coach_clubs, coach_observations, changes = conn.execute(
        """with known as (
             select club_code,coach_id,lag(coach_id) over (partition by club_code order by observed_at) as previous
             from club_coaches where season=%s and coach_id is not null
           )
           select count(distinct club_code),count(*),count(*) filter (where previous<>coach_id)
           from known""", (season,)).fetchone()
    add("Manager and set-piece observations", "collecting" if roles or coach_observations else "missing",
        f"{coach_observations} known coach observations across {coach_clubs} clubs, {changes} observed changes. "
        f"{roles} dated role snapshot batches.")

    if current:
        week, due = current
        attempts = conn.execute(
            """select distinct on (pipeline='preview') pipeline='preview',detail->>'verdict',finished_at
               from pipeline_runs where season=%s and gameweek=%s and deadline=%s and finished_at <= %s
                 and pipeline in ('deadline','private_deadline','preview')
               order by (pipeline='preview'),finished_at desc""", (season, week, due, now)).fetchall()
        for preview, verdict, finished_at in attempts:
            label = "Deadline smoke preview" if preview else "Deadline preparation"
            state = {"READY": "ready", "CHECK FIRST": "check", "NOT READY": "blocked"}.get(verdict, "missing")
            add(label, state,
                f"GW{week} {verdict or 'unavailable'}, run completed {finished_at.isoformat()}.")
        if not any(not preview for preview, _, _ in attempts):
            add("Deadline preparation", "pending", f"No completed decision run for GW{week}.")
        fixtures = conn.execute("select count(*) from fixtures where season=%s and gameweek=%s",
                                (season, week)).fetchone()[0]
        observed = sum(row["gameweek"] == week for row in strict_odds(conn, season, now).values())
        add("Strict bookmaker inputs", "collecting" if observed else "missing",
            f"{observed}/{fixtures} GW{week} fixtures have deadline-eligible market inputs.")
        starts = ablation.pre_deadline_starts(conn, season, week, due, as_of=now)
        add("Minutes forecasts", "collecting" if starts else "missing", f"{len(starts)} player archives for GW{week}.")
        news = ablation.news_coverage(conn, season, due, as_of=now)
        result["open_news_window"] = news
        news_state = "collecting" if news["sweeps"] else "pending" if now < due - timedelta(days=ablation.NEWS_DAYS) else "missing"
        add("News feed and extraction window", news_state,
            f"{len(news['covered_days'])}/{ablation.MIN_COLLECTION_DAYS} qualifying collection days. "
            f"{news['extracted']}/{news['items']} linked items extracted. "
            + ("Extraction coverage threshold reached." if news["extraction_ok"] else "Extraction threshold outstanding."))
        endpoint = prices.endpoint(conn, season, week, due, due - prices.MAX_LEAD)
        state = "collecting" if endpoint else "pending" if now < due - prices.MAX_LEAD else "missing"
        add("Open price observation window", state,
            f"Opens {(due - prices.MAX_LEAD).isoformat()}. "
            + (f"Latest qualifying batch {endpoint[0].isoformat()}." if endpoint else "No eligible batch yet."))
    return result


EO_GRACE = timedelta(hours=8)          # the field sample is due this long after a deadline
PREPARE_BEFORE = timedelta(hours=3)    # a deadline decision run should exist by this long before the deadline


def alerts(result: dict, now: datetime, last_deadline: tuple[int, datetime] | None, eo_sampled: set[int]) -> list[tuple[str, str]]:
    """Missing time-critical observations, as (level, message): error for hosted collection, warning otherwise.

    Evidence that is only waiting for more gameweeks is not an alert.
    """
    rows = {row["dataset"]: row for row in result["rows"]}
    out = []

    def state(name):
        return rows.get(name, {}).get("state")

    if state("Warehouse schema") == "missing":
        out.append(("error", rows["Warehouse schema"]["evidence"]))
    if state("Open price observation window") == "missing":
        out.append(("error", "Deadline price window passed without an eligible batch: "
                             + rows["Open price observation window"]["evidence"]))
    if state("Minutes forecasts") == "missing":
        out.append(("error", "No start-chance archive for the open gameweek."))
    if last_deadline and now - last_deadline[1] > EO_GRACE and last_deadline[0] not in eo_sampled:
        hours = EO_GRACE.total_seconds() / 3600
        out.append(("error", f"GW{last_deadline[0]} effective ownership not sampled {hours:.0f} h after its deadline."))
    if state("News feed and extraction window") == "missing":
        out.append(("warning", "News window: " + rows["News feed and extraction window"]["evidence"]))
    open_deadline = result.get("open_deadline")
    if open_deadline and open_deadline[1] - now < PREPARE_BEFORE and state("Deadline preparation") not in ("ready", "check"):
        hours = PREPARE_BEFORE.total_seconds() / 3600
        message = (f"GW{open_deadline[0]} deadline is under {hours:.0f} h away with no READY or CHECK FIRST "
                   "decision run (run it on the laptop).")
        out.append(("warning", message))
    return out


def main() -> None:
    from fpl_nexus.config import current_season
    from fpl_nexus.db.connection import get_connection

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--season", default=current_season())
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--alert", action="store_true",
                        help="print missing time-critical evidence as GitHub annotations; exit 1 on an error")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    with get_connection() as conn:
        conn.execute("set transaction read only")
        result = scoreboard(conn, args.season)
        now = result["as_of"]
        last = conn.execute("""select id, deadline_time from gameweeks where season = %s and deadline_time <= %s
                               order by deadline_time desc limit 1""", (args.season, now)).fetchone()
        sampled = {week for (week,) in conn.execute(
            "select distinct gameweek from field_samples where season = %s", (args.season,)).fetchall()}
    if args.alert:
        found = alerts(result, now, last, sampled)
        for level, message in found:
            print(f"::{level}::{message}")
        if not found:
            print("No missing time-critical evidence.")
        raise SystemExit(1 if any(level == "error" for level, _ in found) else 0)
    if args.json:
        print(json.dumps(result, default=str, indent=2))
        return
    print(f"Evidence scoreboard for {result['season']} as of {result['as_of'].isoformat()}")
    for row in result["rows"]:
        print(f"{row['state'].upper():11} {row['dataset']:<32} {row['evidence']}")


if __name__ == "__main__":
    main()
