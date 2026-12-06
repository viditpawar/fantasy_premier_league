from fpl_nexus.agents import __main__ as cli

BRIEF = {
    "gameweek": 15, "headline": "Roll.", "status": "ready", "to_check": [],
    "steps": {
        "champion": {"status": "ok", "summary": "Roll.", "action": "roll", "moves": [], "formation": "3-5-2", "bench": [], "starters": [
            {"player": "A", "player_id": 1, "team": "ARS", "position": "MID", "predicted": 5.0}]},
        "minutes": {"status": "ok", "summary": "Fine.", "players": [{"player": "A", "p_start": 0.9}]},
    },
}


def test_debate_runs_two_rounds_on_the_same_data(monkeypatch):
    calls = []

    def fake(system, text):
        calls.append((system, text))
        return ("model-x", "1. A point." if system == cli.DEBATE_AGAINST else "1. Conceded. No change.")

    monkeypatch.setattr(cli, "_opinion", fake)
    result = cli.debate(BRIEF)
    assert result == {"against": {"model": "model-x", "text": "1. A point."},
                      "for": {"model": "model-x", "text": "1. Conceded. No change."}}
    assert calls[0][0] == cli.DEBATE_AGAINST and calls[1][0] == cli.DEBATE_FOR
    assert "1. A point." in calls[1][1] and '"start_chance": 0.9' in calls[1][1]
    assert "1. A point." in cli.render({**BRIEF, "generated_at": "2026-12-06T12:00", "debate": result})


def test_debate_is_skipped_when_no_model_answers(monkeypatch):
    monkeypatch.setattr(cli, "_opinion", lambda system, text: None)
    assert cli.debate(BRIEF) is None
