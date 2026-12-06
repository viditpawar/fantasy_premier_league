"""A served ban is skipped in the history features, as a blank week is."""

from copy import deepcopy

from test_learned import features_at, season_data

from fpl_nexus.advisor.context import without_bans
from fpl_nexus.advisor.features import (
    build_examples,
    mark_suspensions,
    previous_summaries,
)


def player_rows(rows, code):
    return sorted((r for r in rows if r["player_code"] == code), key=lambda r: r["gameweek"])


def test_fifth_yellow_bans_one_match_and_the_next_forecast_ignores_it():
    rows, fixtures = season_data(weeks=8, players=4)
    mine = player_rows(rows, 1)
    for gw, yellows in ((1, 2), (2, 2), (3, 1)):            # 5th yellow in GW3
        mine[gw - 1]["yellow_cards"] = yellows
    mine[3].update(minutes=0, total_points=0)              # GW4 served
    clean = deepcopy(rows)
    for r in clean:
        r["yellow_cards"] = 0
    assert mark_suspensions(rows, fixtures) == 1 and mine[3]["suspended"]
    mark_suspensions(clean, fixtures)
    banned, unexplained = features_at(build_examples(rows, fixtures), 1, 5), features_at(build_examples(clean, fixtures), 1, 5)
    assert banned["minutes_last"] == mine[2]["minutes"]    # the match before the ban
    assert unexplained["minutes_last"] == 0                # a zero with no ban still counts
    assert banned["prior_fixtures"] == 3 and unexplained["prior_fixtures"] == 4
    # last season's summary ignores the ban week too
    assert previous_summaries(rows)[1]["minutes_share"] > previous_summaries(clean)[1]["minutes_share"]


def test_red_card_skips_zeros_until_the_first_appearance_and_never_a_played_match():
    rows, fixtures = season_data(weeks=8, players=4)
    mine = player_rows(rows, 2)
    mine[1]["red_cards"] = 1                               # sent off in GW2
    mine[2].update(minutes=0)                              # GW3 banned
    mine[3].update(minutes=90)                             # GW4 back: the ban was one match
    mine[4].update(minutes=0)                              # GW5 dropped: a real zero
    mark_suspensions(rows, fixtures)
    assert [r["suspended"] for r in mine[1:6]] == [False, True, False, False, False]


def test_late_yellows_after_the_cutoff_and_fpl_status_at_the_deadline():
    rows, fixtures = season_data(weeks=24, players=4)
    mine = player_rows(rows, 3)
    mine[20]["yellow_cards"] = 5                           # 5th yellow in the club's 21st match: no ban
    mine[21].update(minutes=0)
    other = player_rows(rows, 4)
    other[6].update(minutes=0)                             # FPL listed him as suspended (a cup red)
    mark_suspensions(rows, fixtures, {(4, 7)})
    assert not mine[21]["suspended"] and other[6]["suspended"]


def test_the_advisors_recent_form_leaves_out_ban_weeks():
    form = {7: [{"gameweek": 13, "minutes": 0}, {"gameweek": 12, "minutes": 90}], 8: [{"gameweek": 13, "minutes": 0}]}
    assert without_bans(form, {(7, 13)}) == {7: [{"gameweek": 12, "minutes": 90}], 8: [{"gameweek": 13, "minutes": 0}]}
