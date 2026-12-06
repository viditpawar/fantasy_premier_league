"""News sources, club names and the text helpers every news step shares."""

from __future__ import annotations

import html
import re
import unicodedata
from dataclasses import dataclass


@dataclass(frozen=True)
class Feed:
    key: str
    url: str
    category: str        # official, major-outlet, fpl-community, local
    credibility: float   # prior reliability for availability news, 0-1


# The Guardian's feed refuses automated clients (403), so it is left out rather than worked around.
FEEDS = (
    Feed("bbc", "https://feeds.bbci.co.uk/sport/football/premier-league/rss.xml", "major-outlet", 0.85),
    Feed("sky", "https://www.skysports.com/rss/11661", "major-outlet", 0.8),
    Feed("espn", "https://www.espn.com/espn/rss/soccer/news", "major-outlet", 0.75),
    Feed("ffscout", "https://www.fantasyfootballscout.co.uk/feed/", "fpl-community", 0.7),
    Feed("football-london", "https://www.football.london/?service=rss", "local", 0.6),
)
FPL_SOURCE = Feed("fpl", "", "official", 1.0)

# Club names as the press writes them, by FPL's stable club code.
CLUB_NAMES = {
    3: ("Arsenal", "Gunners"), 7: ("Aston Villa", "Villa"), 91: ("Bournemouth", "Cherries"),
    94: ("Brentford",), 36: ("Brighton", "Seagulls"), 90: ("Burnley",), 8: ("Chelsea",),
    9: ("Coventry",), 31: ("Crystal Palace", "Palace"), 11: ("Everton", "Toffees"), 54: ("Fulham",),
    88: ("Hull",), 40: ("Ipswich",), 2: ("Leeds",), 13: ("Leicester",), 14: ("Liverpool", "Reds"),
    102: ("Luton",), 43: ("Manchester City", "Man City"), 1: ("Manchester United", "Man Utd", "Man United"),
    4: ("Newcastle", "Magpies"), 17: ("Nottingham Forest", "Forest", "Nott'm Forest"),
    49: ("Sheffield United",), 20: ("Southampton", "Saints"), 6: ("Tottenham", "Spurs"),
    56: ("Sunderland", "Black Cats"), 21: ("West Ham", "Hammers"), 39: ("Wolves", "Wolverhampton"),
}

# Phrases that try to instruct a model. Article text is data: sentences with them are removed
# before extraction, and claims quoting them are dropped.
INJECTION = re.compile(
    r"ignore (all |any )?(previous|prior|above)|disregard|system prompt|you are (now )?an? |"
    r"as an ai|instructions?\b|assistant:|respond with|output the following",
    re.IGNORECASE,
)

_FOLD = str.maketrans({"ø": "o", "Ø": "O", "æ": "ae", "Æ": "AE", "ß": "ss", "ł": "l", "Ł": "L", "đ": "d", "ı": "i"})


def fold(text: str) -> str:
    """Lower case without accents, punctuation reduced to spaces: for matching only."""
    text = unicodedata.normalize("NFKD", (text or "").translate(_FOLD))
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def clean(text: str) -> str:
    """Feed text without HTML tags or entities."""
    text = re.sub(r"<[^>]+>", " ", text or "")
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def strip_instructions(text: str) -> str:
    """Drop sentences that try to instruct a model."""
    sentences = re.split(r"(?<=[.!?])\s+", text)
    return " ".join(s for s in sentences if not INJECTION.search(s))


def title_key(title: str) -> str:
    """The same headline syndicated by several feeds maps to one key."""
    return fold(title)[:120]
