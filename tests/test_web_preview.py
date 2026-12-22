from datetime import UTC, datetime
from unittest.mock import Mock

from fpl_nexus.agents.web_preview import locked_state


def test_preview_restores_squad_bank_and_transfers_after_free_hit():
    client = Mock()
    client.entry_history.return_value = {
        "current": [{"event": i, "bank": 5 if i == 2 else 0, "event_transfers": 0} for i in (1, 2, 3)],
        "chips": [{"event": 3, "name": "freehit"}],
    }
    client.entry_picks.return_value = {"picks": [{"element": 10, "position": 1}]}
    client.entry_transfers.return_value = [
        {"event": 3, "time": "later", "element_in": 10, "element_in_cost": 69}]
    boot = {"elements": [{"id": 10, "now_cost": 70, "cost_change_start": 5}],
            "chips": [{"name": "freehit", "start_event": 2, "stop_event": 19},
                      {"name": "3xc", "start_event": 1, "stop_event": 19}]}
    state = locked_state(client, 9, "2026-27", 4, boot, datetime.now(UTC))
    client.entry_picks.assert_called_once_with(9, 2)
    assert state["picks"][0]["selling_price"] == 67
    assert state["transfers"] == {"bank": 5, "limit": 2, "made": 0}
    assert state["available_chips"] == ["3xc"] and not state["free_transfers_confirmed"]
