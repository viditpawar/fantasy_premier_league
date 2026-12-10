"""Collection windows: pending, collecting, complete and missed, independent of the open gameweek."""

from datetime import UTC, datetime, timedelta

from fpl_nexus.evaluate import windows
from fpl_nexus.evaluate.windows import (
    COLLECTING,
    COMPLETE,
    MISSED,
    PENDING,
    Window,
    alerts,
    deadline_windows,
    state,
)

DEADLINE = datetime(2026, 12, 12, 13, 30, tzinfo=UTC)          # Saturday 13:30 UTC (13:30 UK)
NEXT = datetime(2026, 12, 15, 18, 0, tzinfo=UTC)
OPENS = DEADLINE - timedelta(hours=2)
MIN = timedelta(minutes=1)


def price(observed=None, due=DEADLINE, week=15):
    return next(w for w in deadline_windows(week, due, {"price_batch": observed}) if w.evidence == "price observation")


def levels(found):
    return [level for level, _ in found]


def test_before_the_window_opens_it_is_pending_and_silent():
    w = price()
    assert state(w, OPENS - MIN) == PENDING
    assert alerts([w], OPENS - MIN) == []


def test_just_after_opening_it_is_collecting_not_missing():
    w = price()
    assert state(w, OPENS + MIN) == COLLECTING
    assert alerts([w], OPENS + MIN) == []


def test_a_capture_inside_the_window_completes_it():
    w = price(OPENS + timedelta(minutes=17))
    assert state(w, OPENS + timedelta(minutes=18)) == COMPLETE
    assert state(w, DEADLINE + timedelta(hours=5)) == COMPLETE
    assert alerts([w], DEADLINE + timedelta(hours=5)) == []


def test_still_missing_just_before_the_deadline_warns():
    found = alerts([price()], DEADLINE - timedelta(minutes=20))
    assert levels(found) == ["warning"] and "20 min" in found[0][1]


def test_missing_after_the_deadline_is_an_error_then_ages_out():
    w = price()
    assert state(w, DEADLINE + MIN) == MISSED
    assert levels(alerts([w], DEADLINE + MIN)) == ["error"]
    assert levels(alerts([w], DEADLINE + windows.FAIL_FOR + MIN)) == ["notice"]   # a few failure emails, not 24
    assert alerts([w], DEADLINE + windows.REPORT_FOR + MIN) == []    # history, no longer an alert


def test_a_missed_window_still_alerts_after_the_next_gameweek_opens():
    deadlines = [(14, DEADLINE - timedelta(days=7)), (15, DEADLINE), (16, NEXT)]
    now = DEADLINE + timedelta(hours=3)                    # GW16 is now the open gameweek
    relevant = windows.relevant_deadlines(deadlines, now)
    assert relevant == [(15, DEADLINE), (16, NEXT)]
    found = alerts([price(None, due, week) for week, due in relevant], now)
    assert found and found[0][1].startswith("GW15 price observation: missed")
    assert all(not message.startswith("GW16") for _, message in found)


def test_a_rescheduled_deadline_reopens_its_window():
    moved = DEADLINE + timedelta(days=1)
    old_capture = OPENS + timedelta(minutes=30)            # taken for the original deadline
    w = price(old_capture, due=moved)
    assert state(w, DEADLINE + MIN) == PENDING             # the old deadline passing is not a miss
    assert state(w, moved - timedelta(minutes=30)) == COLLECTING
    assert state(price(moved - timedelta(minutes=40), due=moved), moved) == COMPLETE


def test_a_delayed_github_run_counts_only_if_it_lands_before_the_deadline():
    late_but_in_time = price(DEADLINE - timedelta(minutes=4))
    too_late = price(DEADLINE + timedelta(minutes=6))
    assert state(late_but_in_time, DEADLINE + MIN) == COMPLETE
    assert state(too_late, DEADLINE + MIN) == MISSED


def test_effective_ownership_has_its_own_post_deadline_window():
    w = next(w for w in deadline_windows(15, DEADLINE, {}) if w.evidence == "effective ownership")
    assert state(w, DEADLINE + timedelta(minutes=30)) == PENDING     # FPL picks are unavailable at first
    assert alerts([w], DEADLINE + timedelta(hours=3)) == []
    assert levels(alerts([w], DEADLINE + timedelta(hours=7))) == ["warning"]
    assert levels(alerts([w], DEADLINE + timedelta(hours=9))) == ["error"]
    sampled = Window(**{**w.__dict__, "observed": DEADLINE + timedelta(hours=4)})
    assert alerts([sampled], DEADLINE + timedelta(hours=9)) == []


def test_observations_forecasts_and_outcomes_are_separate():
    seen = {"price_batch": OPENS + MIN, "outcome_due": True, "outcome": None}
    by_name = {w.evidence: w for w in deadline_windows(15, DEADLINE, seen)}
    after = DEADLINE + timedelta(hours=31)
    assert state(by_name["price observation"], after) == COMPLETE
    assert state(by_name["price forecast"], after) == MISSED
    assert by_name["price forecast"].missed_level == "warning"
    assert by_name["price forecast outcome"].gameweek == 14 and state(by_name["price forecast outcome"], after) == MISSED
    assert by_name["price forecast outcome"].missed_level == "notice"


def test_a_missing_decision_run_is_an_actionable_error_three_hours_out():
    w = next(w for w in deadline_windows(15, DEADLINE, {}) if w.evidence == "deadline decision")
    assert alerts([w], DEADLINE - timedelta(hours=5)) == []
    found = alerts([w], DEADLINE - timedelta(hours=2))
    assert levels(found) == ["error"] and "private deadline pipeline" in found[0][1]
    assert levels(alerts([w], DEADLINE + MIN)) == ["warning"]         # too late to act on: no failure
    done = Window(**{**w.__dict__, "observed": DEADLINE - timedelta(hours=10)})
    assert alerts([done], DEADLINE - timedelta(hours=2)) == []


def test_news_and_start_chances_warn_late_and_differ_in_severity():
    by_name = {w.evidence: w for w in deadline_windows(15, DEADLINE, {})}
    late = DEADLINE - timedelta(hours=5)
    found = {message.split(":")[0]: level for level, message in alerts(list(by_name.values()), late)}
    assert found["GW15 news collection"] == "warning" and found["GW15 start chances"] == "warning"
    missed = {message.split(":")[0]: level for level, message in alerts(list(by_name.values()), DEADLINE + MIN)}
    assert missed["GW15 start chances"] == "error" and missed["GW15 news collection"] == "warning"


def test_window_constants_match_the_rules_they_mirror():
    from fpl_nexus.advisor.field import RECORD_DELAY_HOURS
    from fpl_nexus.evaluate.ablation import NEWS_DAYS
    from fpl_nexus.models.prices import MAX_LEAD

    assert windows.PRICE_LEAD == MAX_LEAD
    assert windows.NEWS_DAYS == NEWS_DAYS
    assert windows.EO_DELAY == timedelta(hours=RECORD_DELAY_HOURS)


def test_an_early_uk_deadline_keeps_the_price_window_on_its_own_date():
    due = datetime(2026, 12, 19, 0, 30, tzinfo=UTC)          # 00:30 UK
    assert windows.price_window_opens(due) == datetime(2026, 12, 19, 0, 0, tzinfo=UTC)
