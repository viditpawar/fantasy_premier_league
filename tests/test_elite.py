"""Top-manager benchmark: aggregates picks, caches, finds elite-backed differentials."""

from fpl_pipeline.advisor.elite import elite_backed, elite_snapshot


class FakeClient:
    def __init__(self):
        self.calls = 0

    def classic_league_standings(self, league_id, page):
        return {"standings": {"results": [{"entry": 1}, {"entry": 2}] if page == 1 else []}}

    def entry_picks(self, entry, gameweek):
        self.calls += 1
        picks = [{"element": 10, "is_captain": entry == 1}, {"element": 20, "is_captain": entry == 2}]
        if entry == 1:
            picks.append({"element": 30, "is_captain": False})
        return {
            "picks": picks,
            "active_chip": "wildcard" if entry == 2 else None,
            "entry_history": {"event_transfers": entry, "event_transfers_cost": 4 if entry == 1 else 0},
        }


def test_snapshot_aggregates_and_caches(tmp_path):
    client = FakeClient()
    snap = elite_snapshot(client, 13, size=2, cache_dir=tmp_path, pause=0)
    assert snap["managers"] == 2
    assert snap["ownership"] == {"10": 100.0, "20": 100.0, "30": 50.0}
    assert snap["captaincy"] == {"10": 50.0, "20": 50.0}
    assert snap["chips"] == {"wildcard": 1} and snap["mean_hit_points"] == 2.0
    calls = client.calls
    assert elite_snapshot(client, 13, size=2, cache_dir=tmp_path, pause=0) == snap
    assert client.calls == calls  # served from the cache


def test_elite_backed_needs_expert_support_and_low_field_ownership():
    snap = {"ownership": {"10": 90.0, "20": 80.0, "30": 40.0, "40": 70.0}}
    field = {10: 60.0, 20: 9.0, 30: 2.0, 40: 20.0}
    assert elite_backed(snap, field, owned={40}) == [20]
