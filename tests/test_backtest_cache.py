"""Cached walk-forward frames are reused only when built from the same code, data and settings (audit V4)."""

import pandas as pd

from fpl_nexus.evaluate import backtest


def frame(weeks=(1, 2)):
    return pd.DataFrame({"player_code": [1] * len(weeks), "gameweek": list(weeks), "learned": [2.0] * len(weeks)})


def test_cache_is_reused_only_with_the_same_fingerprint(tmp_path, monkeypatch):
    monkeypatch.setattr(backtest, "MODEL_DIR", str(tmp_path))
    builds = []

    def build():
        builds.append(1)
        return frame(), "cfg"

    backtest.cached("learned", "2099-00", {1, 2}, build, log=lambda *_: None, fingerprint="a")
    backtest.cached("learned", "2099-00", {1, 2}, build, log=lambda *_: None, fingerprint="a")
    assert len(builds) == 1                                         # same code, data and settings: reused
    backtest.cached("learned", "2099-00", {1, 2}, build, log=lambda *_: None, fingerprint="b")
    assert len(builds) == 2                                         # anything changed: rebuilt
    backtest.cached("learned", "2099-00", {1, 2, 3}, build, log=lambda *_: None, fingerprint="b")
    assert len(builds) == 3                                         # missing gameweeks: rebuilt


def test_a_cache_without_a_fingerprint_is_never_trusted(tmp_path, monkeypatch):
    monkeypatch.setattr(backtest, "MODEL_DIR", str(tmp_path))
    pd.to_pickle({"frame": frame(), "config": "old"}, tmp_path / backtest.CACHE.format(season="2099-00", kind="learned"))
    out = backtest.cached("learned", "2099-00", {1, 2}, lambda: (frame(), "new"), log=lambda *_: None, fingerprint="a")
    assert out["config"] == "new"


def example(code, gameweek, form=1.0, **extra):
    return {"player_code": code, "gameweek": gameweek, "form": form, "target_points": 2, **extra}


def test_learned_digest_sees_feature_changes_in_this_or_earlier_seasons_only():
    data = {"2098-99": {"examples": [example(1, 1)]}, "2099-00": {"examples": [example(1, 1), example(2, 1)]},
            "2100-01": {"examples": [example(1, 1)]}}
    base = backtest.learned_digest(data, "2099-00")
    later = {**data, "2100-01": {"examples": [example(1, 1, form=9.0)]}}
    assert backtest.learned_digest(later, "2099-00") == base        # a later season does not matter
    earlier = {**data, "2098-99": {"examples": [example(1, 1, form=0.5)]}}
    assert backtest.learned_digest(earlier, "2099-00") != base      # e.g. a history fix like A4
    attached = {**data, "2099-00": {"examples": [example(1, 1, nx_goals=0.3), example(2, 1, nx_goals=0.1)]}}
    assert backtest.learned_digest(attached, "2099-00") == base     # Nexus columns attached later are ignored


def test_fingerprint_depends_on_kind_and_settings(monkeypatch):
    monkeypatch.setattr(backtest, "learned_digest", lambda data, season: "d")
    monkeypatch.setattr(backtest, "results_digest", lambda conn, season: "r")
    a = backtest.fingerprint("learned", "2099-00", learned_data={})
    assert a == backtest.fingerprint("learned", "2099-00", learned_data={})
    assert a != backtest.fingerprint("nexus", "2099-00", conn=None)
    one = backtest.fingerprint("ensemble-x", "2099-00", conn=None, learned_data={}, config={"w": 1})
    assert one != backtest.fingerprint("ensemble-x", "2099-00", conn=None, learned_data={}, config={"w": 2})
