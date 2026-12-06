"""Claim-level grounding of news answers (audit V9), judged against a small hand-labelled set."""

import json
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from fpl_nexus.news import retrieve
from fpl_nexus.news.sources import fold

SET = json.loads((Path(__file__).parent / "data" / "news_grounding_cases.json").read_text(encoding="utf-8"))
ASKED = datetime.fromisoformat(SET["asked_at"])
EVIDENCE = [{**item, "published_at": datetime.fromisoformat(item["published_at"])} for item in SET["evidence"]]


def link(text):
    words = set(fold(text).split())
    return [(name, frozenset({code})) for name, code in SET["players"].items() if name in words]


def clubs(text):
    words = set(fold(text).split())
    return sorted({code for name, code in SET["clubs"].items() if name in words})


def verdict(case):
    problem = retrieve.claim_problem(case["claim"], EVIDENCE, case.get("facts", SET["facts"]), ASKED, link, clubs)
    return problem or "keep"


@pytest.mark.parametrize("case", SET["cases"], ids=[c["id"] for c in SET["cases"]])
def test_each_labelled_claim(case):
    got = verdict(case)
    assert (got == "keep") if case["label"] == "keep" else (case["label"] in got), (case["id"], got)


def test_the_check_agrees_with_every_label_and_both_verdicts_occur():
    labels = [c["label"] == "keep" for c in SET["cases"]]
    agree = sum((verdict(c) == "keep") == (c["label"] == "keep") for c in SET["cases"])
    assert agree == len(SET["cases"]) and any(labels) and not all(labels)


def test_ask_rebuilds_the_answer_from_supported_claims_only(monkeypatch):
    claims = [c["claim"] for c in SET["cases"] if c["id"] in ("supported-confirmed", "wrong-player", "speculation-kept")]
    monkeypatch.setattr(retrieve, "search", lambda *a, **k: [{**e, "url": "u", "score": 1.0} for e in EVIDENCE])
    monkeypatch.setattr(retrieve, "fpl_fact_rows", lambda *a, **k: SET["facts"])
    monkeypatch.setattr(retrieve, "model_claims", lambda user, use: (claims, "test-model"))
    monkeypatch.setattr(retrieve, "load_linker", lambda *a: SimpleNamespace(link=lambda text: ([], clubs(text))))
    monkeypatch.setattr(retrieve, "name_index", lambda linker: None)
    monkeypatch.setattr(retrieve, "names_in", lambda text, index: link(text))
    result = retrieve.ask(None, "2026-27", "Is Saka fit?", now=ASKED)
    assert "Saka will miss the derby [1]." in result["answer"]
    assert "Unconfirmed: Saka might be back for the next match [FPL]." in result["answer"]
    assert "Odegaard" not in result["answer"].split("\n")[0]
    assert result["check"]["kept"] == 2 and result["check"]["removed"][0]["reason"].startswith("the cited items")
    monkeypatch.setattr(retrieve, "model_claims", lambda user, use: ([claims[1]], "test-model"))
    empty = retrieve.ask(None, "2026-27", "Is Odegaard fit?", now=ASKED)
    assert empty["answer"].startswith("The stored evidence does not support an answer") and not empty["check"]["supported"]


def test_an_unreadable_local_reply_makes_no_claims(monkeypatch):
    monkeypatch.setattr(retrieve.llm, "chat_json", lambda *a, **k: {"answer": "free text"})
    assert retrieve.model_claims("q", "local") == ([], retrieve.llm.CHAT_MODEL)


def test_loose_names_find_short_names_and_prefer_the_longest():
    linker = SimpleNamespace(players=[
        (7, "Saka", "Bukayo", "Saka", 3), (8, "Rice", "Declan", "Rice", 3), (11, "Timber", "Jurrien", "Timber", 3),
        (12, "J.Timber", "Jurrien", "Timber", 3), (13, "Wilson", "Callum", "Wilson", 21),
        (14, "Wilson", "Harry", "Wilson", 54)])
    index = retrieve.name_index(linker)
    found = dict(retrieve.names_in("Is Saka fit, and will Jurrien Timber start over Wilson?", index))
    assert found["saka"] == {7} and found["jurrien timber"] == {11, 12} and found["wilson"] == {13, 14}
    assert "timber" not in found                          # the longer name took those words
    assert retrieve.names_in("Will the price rise?", index) == []
