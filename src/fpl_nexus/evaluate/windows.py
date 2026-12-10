"""Collection windows for time-critical evidence: pending, collecting, complete or missed.

Each piece of evidence that can only be observed at a particular time has a
window tied to one gameweek's *current* deadline. A window is evaluated on its
own, not through "the open gameweek", so a window that closed without an
observation still raises its alert after the deadline has moved on to the next
gameweek. Observations are matched to the deadline they were taken for, so a
rescheduled deadline re-opens its windows rather than counting an observation
made for the old time.

States:
- pending: the window has not opened;
- collecting: open, nothing qualifying yet (a late warning shortly before it closes);
- complete: a qualifying observation inside the window;
- missed: closed with no qualifying observation (alerted for REPORT_FOR after it closes, at its own
  level for FAIL_FOR and as a notice after that, so one miss is a few failure emails, not 24).

The pure functions here take no database; `collect` gathers the windows.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

PENDING, COLLECTING, COMPLETE, MISSED = "pending", "collecting", "complete", "missed"
UK = ZoneInfo("Europe/London")

REPORT_FOR = timedelta(hours=24)   # a missed window keeps alerting this long after it closes
FAIL_FOR = timedelta(hours=3)      # ...but fails the hourly job (one email each) only this long, then a notice
LOOKBACK = timedelta(hours=36)     # deadlines this recent are still evaluated (EO closes 8 h after one)
PRICE_LEAD = timedelta(hours=2)    # mirrors models.prices.MAX_LEAD (checked by a test)
STARTS_LEAD = timedelta(hours=36)  # a start-chance archive this fresh must exist at the deadline
NEWS_DAYS = 4                      # mirrors evaluate.ablation.NEWS_DAYS (checked by a test)
DECISION_LEAD = timedelta(hours=24)  # the squad state must be confirmed within 24 h of the brief
EO_DELAY = timedelta(hours=1)      # mirrors advisor.field.RECORD_DELAY_HOURS
EO_GRACE = timedelta(hours=8)
EXTRACTION_LEAD = timedelta(hours=24)  # extraction coverage is a ratio: judged on a recent extraction
OUTCOME_GRACE = timedelta(hours=30)  # the daily training run scores last week's price forecast


@dataclass(frozen=True)
class Window:
    evidence: str
    gameweek: int
    opens: datetime
    closes: datetime
    observed: datetime | None
    missed_level: str              # "error", "warning" or "notice"
    late_level: str | None = None  # alert while still collecting close to the end, if any
    warn_before: timedelta = timedelta(0)
    note: str = ""


def state(window: Window, now: datetime) -> str:
    if window.observed is not None and window.opens <= window.observed < window.closes:
        return COMPLETE
    if now < window.opens:
        return PENDING
    if now < window.closes:
        return COLLECTING
    return MISSED


def alerts(windows: list[Window], now: datetime) -> list[tuple[str, str]]:
    """(level, message) for windows about to close empty, or closed empty within REPORT_FOR."""
    out = []
    for w in windows:
        s = state(w, now)
        span = f"{w.opens:%a %d %b %H:%M}–{w.closes:%H:%M} UTC" if w.opens.date() == w.closes.date() \
            else f"{w.opens:%a %d %b %H:%M} to {w.closes:%a %d %b %H:%M} UTC"
        note = f" {w.note}" if w.note else ""
        if s == MISSED and now - w.closes <= REPORT_FOR:
            level = w.missed_level if now - w.closes <= FAIL_FOR else "notice"
            message = f"GW{w.gameweek} {w.evidence}: missed; the window {span} closed without a qualifying observation."
            out.append((level, message + note))
        elif s == COLLECTING and w.late_level and w.closes - now <= w.warn_before:
            minutes = int((w.closes - now).total_seconds() // 60)
            message = f"GW{w.gameweek} {w.evidence}: not collected yet, {minutes} min before the window closes ({span})."
            out.append((w.late_level, message + note))
    return out


def relevant_deadlines(deadlines: list[tuple[int, datetime]], now: datetime) -> list[tuple[int, datetime]]:
    """The open deadline plus those that passed within LOOKBACK, in order."""
    recent = [(week, due) for week, due in deadlines if now - LOOKBACK < due <= now]
    upcoming = next(((week, due) for week, due in deadlines if due > now), None)
    return recent + ([upcoming] if upcoming else [])


def price_window_opens(deadline: datetime) -> datetime:
    """The pre-deadline price batch must be within PRICE_LEAD and on the deadline's UK date."""
    uk_midnight = deadline.astimezone(UK).replace(hour=0, minute=0, second=0, microsecond=0).astimezone(UTC)
    return max(deadline - PRICE_LEAD, uk_midnight)


def deadline_windows(week: int, due: datetime, seen: dict) -> list[Window]:
    """The windows for one deadline from observations already looked up (`seen`)."""
    price_opens = price_window_opens(due)
    windows = [
        Window("price observation", week, price_opens, due, seen.get("price_batch"), "error", "warning",
               timedelta(minutes=45), "Needed for the price model's outcomes; hosted job `prices`, laptop backup."),
        Window("price forecast", week, price_opens, due, seen.get("price_forecast"), "warning"),
        Window("start chances", week, due - STARTS_LEAD, due, seen.get("starts"), "error", "warning",
               timedelta(hours=12), "Archived by the daily training run and the deadline pipeline."),
        Window("news collection", week, due - timedelta(days=NEWS_DAYS), due, seen.get("news"), "warning", "warning",
               timedelta(hours=6), "Needs a sweep with most feeds on 3 of the last 4 days, one in the final 24 h."),
        Window("news extraction", week, due - EXTRACTION_LEAD, due, seen.get("extraction"), "warning",
               "warning", timedelta(hours=6), "Extraction runs on the laptop (Ollama)."),
        Window("deadline decision", week, due - DECISION_LEAD, due, seen.get("decision"), "warning", "error",
               timedelta(hours=3), seen.get("decision_note", "Run the private deadline pipeline on the laptop "
                                    "with a confirmed squad state.")),
        Window("effective ownership", week, due + EO_DELAY, due + EO_GRACE, seen.get("eo"), "error", "warning",
               timedelta(hours=2), "Hosted hourly; FPL serves picks again about 30 minutes after a deadline."),
    ]
    if "outcome_due" in seen:   # last week's price forecast is scored once this deadline's batch exists
        windows.append(Window("price forecast outcome", week - 1, due, due + OUTCOME_GRACE, seen.get("outcome"),
                              "notice", note=seen.get("outcome_note", "")))
    return windows


def collect(conn, season: str, now: datetime | None = None) -> list[Window]:
    """Look up the observations for every relevant deadline and build its windows (read-only)."""
    from fpl_nexus.evaluate import ablation
    from fpl_nexus.models import prices

    now = now or datetime.now(UTC)
    deadlines = conn.execute(
        "select id, deadline_time from gameweeks where season = %s and deadline_time is not null order by deadline_time",
        (season,)).fetchall()
    windows = []
    for week, due in relevant_deadlines(deadlines, now):
        seen: dict = {}
        batch = prices.endpoint(conn, season, week, due, price_window_opens(due))
        if batch:
            seen["price_batch"] = batch[0]
        seen["price_forecast"] = conn.execute(
            """select min(recorded_at) from forecast_runs where season = %s and source = 'prices'
               and deadline_gw = %s and deadline_time = %s and recorded_at < %s""",
            (season, week, due, due)).fetchone()[0]
        seen["starts"] = conn.execute(
            """select max(recorded_at) from minutes_forecasts where season = %s and gameweek = %s
               and deadline_time = %s and recorded_at >= %s and recorded_at < %s""",
            (season, week, due, due - STARTS_LEAD, due)).fetchone()[0]
        cutoff = min(now, due)
        news = ablation.news_coverage(conn, season, due, as_of=cutoff)
        if news["collection_ok"] or news["extraction_ok"]:
            last_sweep, last_extract = conn.execute(
                """select (select max(completed_at) from news_collection_runs where season = %s
                           and completed_at >= %s and completed_at < %s),
                          (select max(extracted_at) from news_items where season = %s
                           and extracted_at >= %s and extracted_at < %s)""",
                (season, due - timedelta(days=NEWS_DAYS), cutoff, season, due - EXTRACTION_LEAD, cutoff)).fetchone()
            seen["news"] = last_sweep if news["collection_ok"] else None
            seen["extraction"] = last_extract if news["extraction_ok"] else None
        decided = conn.execute(
            """select min(finished_at) filter (where detail->>'verdict' in ('READY', 'CHECK FIRST')),
                      (array_agg(detail->>'verdict' order by finished_at desc))[1]
               from pipeline_runs where season = %s and gameweek = %s and deadline = %s
                 and pipeline in ('deadline', 'private_deadline') and finished_at >= %s and finished_at < %s""",
            (season, week, due, due - DECISION_LEAD, due)).fetchone()
        seen["decision"] = decided[0]
        if decided[0] is None and decided[1]:
            seen["decision_note"] = (f"Latest run said {decided[1]}: rerun the private deadline pipeline after "
                                     "confirming the squad, bank and free transfers.")
        seen["eo"] = conn.execute(
            "select min(sampled_at) from field_samples where season = %s and gameweek = %s and sampled_at >= %s",
            (season, week, due)).fetchone()[0]
        previous = conn.execute(
            """select f.id, o.scored_at from forecast_runs f left join price_outcomes o on o.forecast_id = f.id
               where f.season = %s and f.source = 'prices' and f.deadline_gw = %s
               order by f.recorded_at desc limit 1""", (season, week - 1)).fetchone()
        if previous:
            seen["outcome_due"] = True
            seen["outcome"] = previous[1]
            if not batch:
                seen["outcome_note"] = "It cannot be scored: this deadline's price observation is missing."
        windows.extend(deadline_windows(week, due, seen))
    return windows
