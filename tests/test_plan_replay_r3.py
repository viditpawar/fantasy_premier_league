"""R3's realistic optimizer replay: variant files and the fixed reading (choose on tuning, test once)."""

import json

from fpl_nexus.evaluate import plan_replay as pr


def write(directory, season, horizon, hits, weekly, transfers=1, hit_weeks=0):
    weeks = [{"gameweek": g + 1, "points": p, "transfers": transfers, "hits": 1 if g < hit_weeks else 0}
             for g, p in enumerate(weekly)]
    run = {"season": season, "points": sum(weekly), "weekly": weekly, "chips_played": {}, "weeks": weeks}
    (directory / pr.RUN.format(season=season, variant=pr.variant_name(True, horizon, hits))).write_text(json.dumps(run))


def test_d1_keeps_its_file_names_and_r3_variants_get_their_own():
    assert pr.variant_name(True) == "chips" and pr.variant_name(False) == "no-chips"
    assert pr.variant_name(True, 6, 1) == "h6-hits1-chips" and pr.variant_name(False, 1, 0) == "h1-hits0-no-chips"


def test_choice_waits_for_every_tuning_run(tmp_path):
    write(tmp_path, "2023-24", 4, 0, [50, 50])
    out = pr.r3_report(tmp_path)
    assert "chosen" not in out and "h1-hits0" in out["missing"]


def fill_tuning(tmp_path, scores):
    for horizon in pr.R3_HORIZONS:
        for hits in pr.R3_HITS:
            for season in pr.TUNING:
                write(tmp_path, season, horizon, hits, [scores.get((horizon, hits), 100), 0])


def test_within_one_percent_the_shorter_horizon_then_fewer_hits_wins(tmp_path):
    fill_tuning(tmp_path, {(6, 1): 1000, (3, 0): 995, (3, 1): 999})
    out = pr.r3_report(tmp_path)
    assert out["chosen"] == "h3-hits0"                    # 1,990 is within 1% of 2,000; shorter than h6
    assert out["value_of_one_hit"]["h3"] == 8 and out["test"] == "not run yet"


def test_the_chosen_setting_is_judged_once_against_d1_on_the_test_seasons(tmp_path):
    fill_tuning(tmp_path, {(6, 1): 1000})
    for season in pr.TEST:
        write(tmp_path, season, 4, 0, [60, 60, 60])        # D1's setting
        write(tmp_path, season, 6, 1, [70, 50, 61])
    out = pr.r3_report(tmp_path)
    assert out["chosen"] == "h6-hits1" and out["test"]["difference"] == 2
    assert out["verdict"].startswith("h6-hits1 replaces")
    for season in pr.TEST:
        write(tmp_path, season, 6, 1, [70, 50, 59])
    assert pr.r3_report(tmp_path)["verdict"] == "D1's setting stays"


def test_d1_chosen_means_no_change(tmp_path):
    fill_tuning(tmp_path, {(4, 0): 1000})
    assert pr.r3_report(tmp_path)["verdict"].startswith("D1's setting chosen")
