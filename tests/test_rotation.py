"""Club rotation profiles from line-ups."""

from fpl_nexus.models import rotation


def test_changes_early_exits_and_substitutes():
    rows = []
    for fixture, starters in ((1, range(1, 12)), (2, [*range(1, 10), 12, 13])):     # two changes in match 2
        for player in starters:
            rows.append((7, fixture, fixture, player, 60 if player == 1 else 90, True))
        rows.append((7, fixture, fixture, 20, 25, False))                             # one substitute each time
    clubs = rotation.match_lineups(rows)
    item = rotation.profile(clubs[7])
    assert item["matches"] == 2 and item["changes_per_match"] == 2 and item["players_started"] == 13
    assert item["early_off_share"] == round(2 / 22, 3) and item["subs_per_match"] == 1
