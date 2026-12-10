"""The stdlib gate that lets the half-hourly price job skip installing anything outside the window."""

from datetime import UTC, datetime, timedelta

from fpl_nexus.ingest.deadline_gate import EARLY, in_window, next_deadline
from fpl_nexus.models.prices import MAX_LEAD

DEADLINE = datetime(2026, 12, 12, 13, 30, tzinfo=UTC)


def test_the_gate_opens_before_the_collectors_own_window_and_closes_at_the_deadline():
    assert EARLY > MAX_LEAD
    assert in_window(DEADLINE, DEADLINE - MAX_LEAD - timedelta(minutes=10))
    assert not in_window(DEADLINE, DEADLINE - EARLY - timedelta(minutes=1))
    assert not in_window(DEADLINE, DEADLINE)
    assert not in_window(None, DEADLINE)


def test_the_next_deadline_comes_from_fpl_events():
    events = [{"deadline_time": "2026-12-06T11:00:00Z"}, {"deadline_time": "2026-12-12T13:30:00Z"},
              {"deadline_time": None}, {"deadline_time": "2026-12-15T18:00:00Z"}]
    assert next_deadline(events, DEADLINE - timedelta(days=1)) == DEADLINE
    assert next_deadline(events, DEADLINE + timedelta(days=9)) is None
