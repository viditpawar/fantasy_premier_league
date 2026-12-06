"""News evidence (audit V8) and the confirmed-news safety check (audit V10)."""

from datetime import UTC, datetime

from fpl_nexus.agents import brief
from fpl_nexus.news import extract

QUOTE = "Arteta confirmed Saka will miss the derby with a hamstring strain"


def claim(source, status, quote=QUOTE, credibility=0.8, confirmed=True, key=None, day=10, hour=12):
    return {"source": source, "status": status, "credibility": credibility, "confirmed": confirmed,
            "title_key": key or f"{source}-{status}-{day}-{hour}", "expected_return": None,
            "url": f"https://{source}", "quote": quote, "published_at": datetime(2026, 12, day, hour, tzinfo=UTC)}


def test_one_statement_repeated_by_five_outlets_counts_once():
    one = extract.combine([claim("bbc", "out")])
    five = extract.combine([claim(s, "out") for s in ("bbc", "sky", "espn", "mirror", "sun")])
    assert five["confidence"] == one["confidence"] and five["independent_sources"] == 1


def test_one_outlets_many_articles_count_once():
    one = extract.combine([claim("bbc", "out", quote="Saka ruled out of the derby by injury")])
    many = extract.combine([claim("bbc", "out", quote=f"Saka injury update number {i} for the derby", hour=i)
                            for i in range(1, 6)])
    assert many["confidence"] == one["confidence"]


def test_independent_outlets_with_different_statements_add_up():
    a = claim("bbc", "out", quote="Saka ruled out of the derby by injury")
    b = claim("sky", "out", quote="Arteta says hamstring problem keeps Saka out")
    assert extract.combine([a, b])["confidence"] > extract.combine([a])["confidence"]


def test_contradicting_reports_never_raise_the_reported_status():
    out = claim("bbc", "out", quote="Saka ruled out of the derby by injury")
    alone = extract.combine([out])
    contested = extract.combine([out, claim("sky", "available", quote="Saka is fit and available for the derby")])
    assert contested["scores"]["out"] == alone["confidence"]
    assert contested["contradiction"]
    assert extract.combine([claim("bbc", "doubt", quote="Saka a doubt with a knock"),
                            claim("sky", "available", quote="Saka is fit and available")])["contradiction"]


def test_a_newer_confirmed_report_resolves_and_wins_without_fpl():
    old = [claim("bbc", "out", quote="Saka ruled out of the derby by injury", confirmed=False, day=8),
           claim("sky", "out", quote="hamstring problem keeps Saka out", confirmed=False, day=8)]
    new = claim("club", "available", quote="Arteta confirmed Saka is fit to play", day=11)
    verdict = extract.combine(old + [new])
    assert verdict["status"] == "available" and not verdict["contradiction"]


def test_an_older_official_status_is_kept_but_a_newer_confirmed_report_is_flagged():
    fpl = claim("fpl", "available", quote="FPL lists Saka as available", credibility=1.0, day=9)
    newer = claim("bbc", "out", quote="Arteta confirmed Saka will miss the derby", day=11)
    verdict = extract.combine([fpl, newer])
    assert verdict["status"] == "available" and verdict["official"]
    assert verdict["newer_than_official"]["status"] == "out"       # not dropped silently


def test_scores_are_labelled_heuristic():
    assert "not a calibrated probability" in extract.combine([claim("bbc", "out")])["confidence_kind"]


# --- the safety check ---------------------------------------------------------------------------------------


def signal(code, status="out", confirmed=True, official=False, contradiction=False, newer=None):
    return {"player_code": code, "player": "Saka", "kind": "injury", "status": status, "confirmed": confirmed,
            "official": official, "contradiction": contradiction, "sources": ["bbc"], "quote": QUOTE,
            "newer_than_official": newer}


def test_confirmed_absences_need_confirmation_and_no_contradiction():
    codes = {7: "Saka"}
    assert brief.confirmed_absences({"signals": [signal(7)]}, codes)
    assert not brief.confirmed_absences({"signals": [signal(7, confirmed=False)]}, codes)      # uncertain: warning only
    assert not brief.confirmed_absences({"signals": [signal(7, contradiction=True)]}, codes)
    assert not brief.confirmed_absences({"signals": [signal(8)]}, codes)                       # not in the XI
    assert not brief.confirmed_absences({"signals": [signal(7, status="doubt")]}, codes)
    flagged = brief.confirmed_absences({"signals": [signal(7, status="available", official=True,
                                                           newer={"status": "out", "source": "bbc", "quote": QUOTE})]},
                                       codes)
    assert flagged and "newer than FPL" in flagged[0]
    assert brief.confirmed_absences(None, codes) == []
