"""Team news: validated, sourced, and only ever lowers availability."""

from datetime import UTC, datetime

import pytest

from fpl_pipeline.advisor.model import apply_ranking_policy, weekly_availability
from fpl_pipeline.advisor.news import apply_news, validate_news
from fpl_pipeline.advisor.rules import available

NOW = datetime(2026, 11, 30, 12, tzinfo=UTC)


def player(pid=1, name="Cherki", team="MCI", status="a"):
    return {
        "player_id": pid,
        "player": name,
        "team": team,
        "status": status,
        "chance_of_playing_next_round": None,
        "news": "",
        "upcoming_fixtures": [
            {"gameweek": gw, "kickoff_time": f"2026-12-{day:02d}T15:00:00+00:00"}
            for gw, day in ((13, 2), (14, 6), (15, 13), (16, 20))
        ],
    }


def item(**changes):
    base = {
        "player": "Cherki", "team": "MCI", "status": "rotation", "availability": 0.3,
        "return_date": None, "detail": "Left out of the matchday squad.",
        "source": "https://example.com/news", "published": "2026-11-29",
    }
    base.update(changes)
    return base


def test_rotation_lowers_every_horizon_week():
    p = player()
    news = validate_news([item()], [p], NOW)
    apply_news([p], news["applied"], 13)
    assert [weekly_availability(p, gw) for gw in (13, 14, 15, 16)] == [0.3] * 4
    assert available(p)  # still selectable, just predicted lower
    profile = apply_ranking_policy(p, {"selected": "learned"}, {"points": {13: 5.0, 14: 5.0}})
    assert profile["predicted_points"] == {13: 1.5, 14: 1.5}


def test_out_until_a_date_makes_the_player_unavailable_only_until_then():
    p = player()
    news = validate_news([item(status="out", availability=None, return_date="2026-12-10")], [p], NOW)
    apply_news([p], news["applied"], 13)
    assert not available(p)
    assert [weekly_availability(p, gw) for gw in (13, 14, 15)] == [0.0, 0.0, 1.0]


def test_doubt_affects_only_the_coming_gameweek():
    p = player()
    apply_news([p], validate_news([item(status="doubt", availability=0.75)], [p], NOW)["applied"], 13)
    assert p["status"] == "d" and p["chance_of_playing_next_round"] == 75
    assert [weekly_availability(p, gw) for gw in (13, 14)] == [0.75, 1.0]


def test_news_never_raises_availability_above_fpl():
    p = player(status="s")
    p.update(chance_of_playing_next_round=0, news="Suspended until 13 Dec")
    news = validate_news([item(status="fit", availability=1.0)], [p], NOW)
    assert not news["applied"] and news["info"]
    apply_news([p], news["applied"], 13)
    assert weekly_availability(p, 13) == 0.0


@pytest.mark.parametrize(
    "changes,reason",
    [
        ({"player": "Cherky"}, "identify exactly one"),
        ({"team": "LIV"}, "identify exactly one"),
        ({"source": None}, "source"),
        ({"published": "2025-11-29"}, "publication"),
        ({"availability": 1.5}, "between 0 and 1"),
        ({"status": "maybe"}, "unknown status"),
        ({"status": "out", "return_date": "next week"}, "return date"),
    ],
)
def test_bad_items_are_rejected_with_a_reason(changes, reason):
    news = validate_news([item(**changes)], [player()], NOW)
    assert not news["applied"]
    assert reason in news["rejected"][0]["reason"]


def test_no_news_items_are_ignored():
    news = validate_news([item(status="no_news", source=None, published=None)], [player()], NOW)
    assert news == {"applied": [], "info": [], "rejected": []}
