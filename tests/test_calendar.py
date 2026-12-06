from datetime import UTC, datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from fpl_nexus.ingest import calendar as ingest
from fpl_nexus.models import calendar

BASE = datetime(2025, 8, 16, 14, 0, tzinfo=UTC)


def api_match(match_id, kickoff, home, away, name_home="H", name_away="A", status="FINISHED"):
    return {"id": match_id, "utcDate": kickoff.strftime("%Y-%m-%dT%H:%M:%SZ"), "status": status, "stage": "LEAGUE_STAGE",
            "homeTeam": {"id": home, "name": name_home}, "awayTeam": {"id": away, "name": name_away}}


def test_club_map_resolves_shared_kickoffs_from_unique_ones():
    later = BASE + timedelta(days=7)
    api = [api_match(1, BASE, 100, 200),                   # alone at its kickoff: pairs 100->3, 200->14
           api_match(2, later, 100, 300), api_match(3, later, 400, 200)]   # shared kickoff, resolved by known clubs
    fpl = [(BASE, 3, 14), (later, 3, 43), (later, 1, 14)]
    mapping, differ = ingest.club_map(api, fpl)
    assert mapping == {100: 3, 200: 14, 300: 43, 400: 1}
    assert differ == 0


def test_club_map_refuses_when_matches_disagree_with_fpl():
    api = [api_match(1, BASE, 100, 200)] + [api_match(i, BASE + timedelta(days=i), 100, 200) for i in range(2, 5)]
    fpl = [(BASE, 3, 14)] + [(BASE + timedelta(days=i), 14, 3) for i in range(2, 5)]   # reversed pairings
    with pytest.raises(ValueError, match="Club matching failed"):
        ingest.club_map(api, fpl)


def test_europe_rows_keep_matches_with_a_premier_league_club():
    matches = [api_match(10, BASE, 100, 999, "Arsenal FC", "Foreign FC"), api_match(11, BASE, 998, 999)]
    rows = ingest.europe_rows(matches, {100: 3}, "2025-26", "CL")
    assert len(rows) == 1
    assert rows[0]["home_code"] == 3 and rows[0]["away_code"] is None and rows[0]["kickoff"] == BASE


class FakeResponse:
    def __init__(self, status, headers, body=None):
        self.status_code, self.headers, self._body = status, headers, body or {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)

    def json(self):
        return self._body


class FakeSession:
    def __init__(self, responses):
        self.responses, self.calls = list(responses), []

    def get(self, url, timeout, headers):
        self.calls.append((url, headers))
        return self.responses.pop(0)


def test_client_waits_on_rate_limits_and_low_allowance():
    session = FakeSession([
        FakeResponse(429, {"X-RequestCounter-Reset": "12"}),
        FakeResponse(200, {"X-RequestCounter-Reset": "30", "X-Requests-Available-Minute": "1"}, {"matches": []}),
    ])
    waits = []
    client = ingest.Client("key", session=session, sleep=waits.append, log=lambda *_: None)
    assert client.get("/competitions/CL/matches?season=2025") == {"matches": []}
    assert waits == [13, 31]
    assert session.calls[0][1]["X-Auth-Token"] == "key"


def days(moment):
    return moment.timestamp() / 86400


def test_congestion_counts_europe_either_side_but_not_the_fixture_itself():
    kickoff = days(BASE)
    times = np.array([days(BASE - timedelta(days=10)), days(BASE - timedelta(days=3)), kickoff,
                      days(BASE + timedelta(days=3)), days(BASE + timedelta(days=6))])
    europe = np.array([False, True, False, True, False])
    since, before, after, recent = calendar.congestion(times, europe, kickoff)
    assert since == pytest.approx(3.0)
    assert (before, after, recent) == (1.0, 1.0, 2.0)
    since, before, after, recent = calendar.congestion(times[2:3], europe[2:3], kickoff)
    assert (since, before, after, recent) == (calendar.CAP, 0.0, 0.0, 0.0)


def test_add_features_leaves_seasons_without_a_calendar_missing():
    schedule = {("2025-26", 3): (np.array([days(BASE) - 3, days(BASE)]), np.array([True, False]))}
    frame = pd.DataFrame({"season": ["2022-23", "2025-26", "2025-26"], "club": [3, 3, 14],
                          "kickoff": [days(BASE)] * 3})
    out = calendar.add_features(frame, schedule)
    assert out.loc[0, calendar.FEATURES].isna().all()
    assert out.loc[1, "europe_before"] == 1.0 and out.loc[1, "days_since_club_match"] == pytest.approx(3.0)
    assert out.loc[2, calendar.FEATURES].isna().all()           # club without a schedule entry


def test_rule_needs_affected_gain_interval_and_no_overall_loss():
    good = {s: {"affected_gain": 0.01, "gain": 0.0001} for s in calendar.SEASONS}
    assert calendar.rule(good, (0.001, 0.02))["passed"]
    assert not calendar.rule(good, (-0.001, 0.02))["passed"]
    worse = {**good, calendar.SEASONS[0]: {"affected_gain": 0.01, "gain": -0.0001}}
    assert not calendar.rule(worse, (0.001, 0.02))["passed"]


def test_interval_resamples_whole_gameweeks():
    rows = pd.DataFrame({"season": ["s"] * 4, "gameweek": [1, 1, 2, 2],
                         "base": [1.0, 1.0, 1.0, 1.0], "calendar": [0.9, 0.9, 0.8, 0.8]})
    low, high = calendar.interval(rows, draws=200)
    assert 0.1 - 1e-9 <= low <= high <= 0.2 + 1e-9
