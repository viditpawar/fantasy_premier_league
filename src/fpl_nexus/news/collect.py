"""Collect news items: RSS headlines and FPL's own status news, linked to players and clubs."""

from __future__ import annotations

import hashlib
import re
import xml.etree.ElementTree as ET
from collections import defaultdict
from datetime import UTC, date, datetime
from email.utils import parsedate_to_datetime

import requests

from fpl_nexus.news.sources import (
    CLUB_NAMES,
    FEEDS,
    FPL_SOURCE,
    Feed,
    clean,
    fold,
    title_key,
)

USER_AGENT = "Mozilla/5.0 (compatible; fpl-nexus/0.1; personal research)"
ATOM = "{http://www.w3.org/2005/Atom}"


def _time(text: str | None) -> datetime | None:
    if not text:
        return None
    try:
        moment = parsedate_to_datetime(text)
    except (TypeError, ValueError):
        try:
            moment = datetime.fromisoformat(text.strip())
        except ValueError:
            return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def parse_feed(xml_text: str) -> list[dict]:
    """Title, summary, link and publication time of each RSS or Atom entry."""
    root = ET.fromstring(xml_text.encode("utf-8") if isinstance(xml_text, str) else xml_text)
    entries = []
    for item in root.iter("item"):
        entries.append({"title": clean(item.findtext("title")), "summary": clean(item.findtext("description")),
                        "url": (item.findtext("link") or "").strip(), "published_at": _time(item.findtext("pubDate"))})
    for item in root.iter(f"{ATOM}entry"):
        link = item.find(f"{ATOM}link")
        entries.append({"title": clean(item.findtext(f"{ATOM}title")),
                        "summary": clean(item.findtext(f"{ATOM}summary") or item.findtext(f"{ATOM}content")),
                        "url": (link.get("href") if link is not None else "") or "",
                        "published_at": _time(item.findtext(f"{ATOM}published") or item.findtext(f"{ATOM}updated"))})
    # Summaries are excerpts: keep them short, never whole articles.
    return [{**e, "summary": e["summary"][:600]} for e in entries if e["title"] and e["url"]]


class Linker:
    """Finds the clubs and players an item is about.

    A player is linked by his full name, or by his short FPL name when it is
    unambiguous and either long enough to be distinctive or his club is named too.
    """

    def __init__(self, players: list[tuple[int, str, str, str, int]]):
        # players: (code, web_name, first_name, second_name, club_code)
        self.players = players
        self.clubs = {code: [fold(n) for n in names] for code, names in CLUB_NAMES.items()}
        self.by_short = defaultdict(list)
        self.full = {}
        for code, web, first, second, club in players:
            self.by_short[fold(web)].append((code, club))
            # The press shortens long registered names ("Rodrigo Muniz Carvalho" is "Rodrigo Muniz").
            given, family = fold(first).split(), fold(second).split()
            variants = {fold(f"{first} {second}"), fold(f"{first} {web}")}
            if given and family:
                variants |= {f"{given[0]} {family[-1]}", f"{given[0]} {family[0]}"}
            for full in variants:
                if len(full.split()) >= 2:
                    self.full.setdefault(full, code)

    @staticmethod
    def _has(text: str, phrase: str) -> bool:
        return bool(phrase) and re.search(rf"(?<![a-z0-9]){re.escape(phrase)}(?![a-z0-9])", text) is not None

    def link(self, text: str) -> tuple[list[int], list[int]]:
        folded = fold(text)
        clubs = sorted(code for code, names in self.clubs.items() if any(self._has(folded, n) for n in names))
        players: set[int] = set()
        # Longest names first, and each match blanks its words, so "Thomas" cannot match
        # inside "Thomas-Asante" and "Timber" cannot match again inside "Jurrien Timber".
        names = [(full, "full", code) for full, code in self.full.items()]
        names += [(short, "short", owners) for short, owners in self.by_short.items()]
        for name, kind, owner in sorted(names, key=lambda n: -len(n[0])):
            if not self._has(folded, name):
                continue
            if kind == "full":
                found = owner
            else:
                named_club = [code for code, club in owner if club in clubs]
                if len(named_club) == 1:
                    found = named_club[0]
                elif len(owner) == 1 and len(name) >= 6:
                    found = owner[0][0]
                else:
                    continue
            players.add(found)
            folded = re.sub(rf"(?<![a-z0-9]){re.escape(name)}(?![a-z0-9])", " ", folded)
        return sorted(players), clubs


def load_linker(conn, season: str) -> Linker:
    rows = conn.execute(
        """select p.code, p.web_name, coalesce(p.first_name, ''), coalesce(p.second_name, ''), t.code
           from players p join teams t on t.season = p.season and t.id = p.team_id
           where p.season = %s""", (season,)).fetchall()
    return Linker([tuple(r) for r in rows])


def feed_items(feed: Feed, linker: Linker, season: str, text: str) -> list[dict]:
    items = []
    for entry in parse_feed(text):
        players, clubs = linker.link(f"{entry['title']}. {entry['summary']}")
        items.append({**entry, "season": season, "source": feed.key, "category": feed.category,
                      "credibility": feed.credibility, "title_key": title_key(entry["title"]),
                      "player_codes": players, "club_codes": clubs})
    return items


# --- FPL's own news ------------------------------------------------------------

STATUS = {"i": ("injury", "out"), "s": ("suspension", "out"), "u": ("other", "out"),
          "n": ("other", "out"), "d": ("injury", "doubt"), "a": ("return", "available")}
RETURN = re.compile(r"expected back (\d{1,2}) ([A-Za-z]{3})", re.IGNORECASE)
MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov",
                                      "dec"), start=1)}


def expected_return(news: str, published: datetime) -> date | None:
    """FPL's 'Expected back 13 Dec' as a date on or after publication."""
    found = RETURN.search(news or "")
    if not found or found.group(2).lower() not in MONTHS:
        return None
    month, day = MONTHS[found.group(2).lower()], int(found.group(1))
    year = published.year + (1 if month < published.month - 6 else 0)
    try:
        return date(year, month, day)
    except ValueError:
        return None


def fpl_status_signal(status: str, chance: int | None, news: str) -> tuple[str, str] | None:
    """FPL's own status as (kind, status); None when there is nothing to say."""
    if status not in STATUS or (status == "a" and not news):
        return None
    kind, state = STATUS[status]
    if status == "i" and chance not in (None, 0):
        state = "doubt"
    if kind == "injury" and re.search(r"suspend", news or "", re.IGNORECASE):
        kind = "suspension"
    return kind, state


def fpl_items(conn, season: str, since: datetime) -> list[dict]:
    """One item per distinct news text FPL published for a player (from the snapshots)."""
    rows = conn.execute(
        """select distinct on (s.player_code, s.news) s.player_code, p.web_name, t.code, s.status, s.news,
                  coalesce(s.news_added, s.taken_at), s.chance_of_playing_next_round
           from player_snapshots s
           join players p on p.season = s.season and p.code = s.player_code
           join teams t on t.season = p.season and t.id = p.team_id
           where s.season = %s and s.news <> '' and s.taken_at >= %s
           order by s.player_code, s.news, s.taken_at""", (season, since)).fetchall()
    items = []
    for code, name, club, status, news, published, chance in rows:
        digest = hashlib.sha1(news.encode("utf-8")).hexdigest()[:10]
        items.append({
            "season": season, "source": FPL_SOURCE.key, "category": FPL_SOURCE.category,
            "credibility": FPL_SOURCE.credibility, "url": f"fpl://{season}/{code}/{digest}",
            "title": f"{name}: {news}", "summary": news, "title_key": title_key(f"{name} {news}"),
            "published_at": published, "player_codes": [code], "club_codes": [club],
            "fpl_status": status, "fpl_chance": chance,
        })
    return items


# --- storage -----------------------------------------------------------------


def store(conn, items: list[dict], retrieved_at: datetime | None = None) -> list[int]:
    """Insert new items (by URL); returns the ids of those inserted."""
    ids = []
    retrieved_at = retrieved_at or datetime.now(UTC)
    for item in items:
        row = conn.execute(
            """insert into news_items (season, source, category, credibility, url, title, summary, title_key,
                   published_at, player_codes, club_codes, retrieved_at)
               values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
               on conflict (url) do nothing returning id""",
            (item["season"], item["source"], item["category"], item["credibility"], item["url"], item["title"],
             item["summary"], item["title_key"], item["published_at"], item["player_codes"], item["club_codes"],
             retrieved_at),
        ).fetchone()
        if row:
            ids.append(row[0])
            item["id"] = row[0]
    return ids


def record_fpl_signals(conn, items: list[dict]) -> int:
    """FPL's own news becomes signals by rule, with no model involved."""
    count = 0
    for item in items:
        if "id" not in item:
            continue
        signal = fpl_status_signal(item["fpl_status"], item["fpl_chance"], item["summary"])
        if signal is None:
            continue
        kind, status = signal
        published = item["published_at"] or datetime.now(UTC)
        conn.execute(
            """insert into news_signals (item_id, season, player_code, kind, status, expected_return, confirmed,
                   quote, extractor, created_at)
               values (%s, %s, %s, %s, %s, %s, true, %s, 'fpl-rule', clock_timestamp())
               on conflict (item_id, player_code, kind) do nothing""",
            (item["id"], item["season"], item["player_codes"][0], kind, status,
             expected_return(item["summary"], published), item["summary"][:300]))
        conn.execute("update news_items set extracted_at = clock_timestamp() where id = %s", (item["id"],))
        count += 1
    return count


def collect(conn, season: str, since: datetime, feeds=FEEDS, log=print) -> dict:
    """Every feed (a failure skips that feed only), then FPL's own news."""
    linker = load_linker(conn, season)
    summary = {}
    for feed in feeds:
        try:
            response = requests.get(feed.url, timeout=30, headers={"User-Agent": USER_AGENT})
            retrieved_at = datetime.now(UTC)
            response.raise_for_status()
            items = feed_items(feed, linker, season, response.text)
            summary[feed.key] = {"entries": len(items), "new": len(store(conn, items, retrieved_at))}
        except Exception as exc:  # noqa: BLE001 - one broken feed must not stop the rest
            summary[feed.key] = {"error": str(exc)[:200]}
        log(f"  [news] {feed.key}: {summary[feed.key]}")
    items = fpl_items(conn, season, since)
    new = store(conn, items)
    summary["fpl"] = {"entries": len(items), "new": len(new), "signals": record_fpl_signals(conn, items)}
    log(f"  [news] fpl: {summary['fpl']}")
    from psycopg.types.json import Jsonb

    conn.execute("insert into news_collection_runs (season, sources) values (%s, %s)",
                 (season, Jsonb({key: "error" not in value for key, value in summary.items()})))
    return summary
