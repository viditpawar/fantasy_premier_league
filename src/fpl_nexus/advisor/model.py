"""Explainable ranking and squad decisions. Scores are NOT expected points.

All inputs must be known before the target deadline. Parameters are conservative
policy choices, not fitted or calibrated probabilities.
"""

import re
from collections import Counter
from datetime import date, datetime
from itertools import combinations, product
from statistics import median

from .news import news_factor
from .rules import available, legal_swap

MODEL_VERSION = "minutes-fixtures-v3"
HORIZON = 4
MIN_GAIN = 1.5
LINEUP_TIE_MARGIN = 0.75
TRANSFER_TIE_MARGIN = MIN_GAIN
# Differential (rank-gain) suggestions sit beside the main decision and never
# replace it. A player is a differential at or below this ownership (percent).
DIFFERENTIAL_OWNERSHIP = 15.0
# Largest predicted-score shortfall a differential captain may carry against
# the default captain for the target gameweek.
CAPTAIN_DIFFERENTIAL_MARGIN = 1.0
GOAL_POINTS = {"GKP": 6, "DEF": 6, "MID": 5, "FWD": 4}
PRIOR = {"GKP": 2.5, "DEF": 2.5, "MID": 3.0, "FWD": 3.0}
FORMATIONS = [
    (d, m, 10 - d - m)
    for d, m in product(range(3, 6), range(2, 6))
    if 1 <= 10 - d - m <= 3
]


def performance_profile(player: dict) -> dict:
    """Normalize past doubles, exclude blanks, shrink hauls and short samples.

    Minutes enter the observed per-fixture return already; applying a second
    minutes multiplier would penalize substitutes twice. Only a recent change
    in minutes is applied separately.
    """
    rows = sorted(
        player.get("recent_form", []), key=lambda r: r["gameweek"], reverse=True
    )
    rows = [r for r in rows if r.get("fixture_count", 1) > 0][:8]
    if not rows:
        return {
            "rating": 0.0,
            "minutes_per_fixture": None,
            "recent_minutes": None,
            "sample_matches": 0,
            "confidence": "unknown",
            "underlying_matches": 0,
            "haul_share": None,
        }
    latest = rows[0]["gameweek"]
    weights = [0.5 ** ((latest - r["gameweek"]) / 4) for r in rows]
    counts = [r.get("fixture_count", 1) for r in rows]
    matches = sum(counts)
    denominator = sum(w * n for w, n in zip(weights, counts))
    minutes = sum(w * r["minutes"] for w, r in zip(weights, rows)) / denominator
    per_match = [float(r["total_points"]) / n for r, n in zip(rows, counts)]
    # A single recent haul must not dominate five ordinary appearances.
    cap = max(6.0, median(per_match) + 4.0)
    returns = []
    underlying_matches = 0
    for row, count, actual in zip(rows, counts, per_match):
        value = actual
        if all(
            row.get(k) is not None
            for k in ("expected_goals", "expected_assists", "goals_scored", "assists")
        ):
            goal_points = GOAL_POINTS[player["position"]]
            underlying = (
                float(row["total_points"])
                - goal_points * row["goals_scored"]
                - 3 * row["assists"]
                + goal_points * float(row["expected_goals"])
                + 3 * float(row["expected_assists"])
            ) / count
            value = 0.4 * actual + 0.6 * underlying
            underlying_matches += count
        returns.append(max(-2.0, min(cap, value)))
    mean = sum(w * n * v for w, n, v in zip(weights, counts, returns)) / denominator
    # Prior scales with actual participation; a non-playing reserve gets no
    # invented appearance points from shrinkage.
    prior = PRIOR[player["position"]] * min(1.0, minutes / 75)
    rating = (mean * matches + prior * 3) / (matches + 3)
    recent = rows[:2]
    recent_minutes = sum(r["minutes"] for r in recent) / sum(counts[:2])
    if minutes > 0:
        rating *= min(1.0, (recent_minutes + 15) / (minutes + 15))
    chance = player.get("chance_of_playing_next_round")
    # Unknown doubtful status deserves a conservative risk adjustment.
    risk = (
        chance / 100
        if chance is not None
        else 0.75
        if player.get("status") == "d"
        else 1
    )
    if not available(player):
        risk = 0
    total_positive = sum(max(0, float(r["total_points"])) for r in rows)
    return {
        "rating": round(max(0, rating) * risk, 4),
        "minutes_per_fixture": round(minutes, 1),
        "recent_minutes": round(recent_minutes, 1),
        "sample_matches": matches,
        "confidence": "low" if matches < 4 or recent_minutes < 60 else "medium",
        "underlying_matches": underlying_matches,
        "haul_share": round(
            max(max(0, float(r["total_points"])) for r in rows) / total_positive, 3
        )
        if total_positive
        else 0,
    }


RETURN_DATE = re.compile(
    r"(?:until|expected back|back on)\s+(\d{1,2})\s+([A-Za-z]{3})", re.IGNORECASE
)
MONTHS = {m: i for i, m in enumerate(
    ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1
)}


def return_date(player: dict) -> date | None:
    """The date FPL news says an unavailable player returns, if it gives one.

    FPL writes "Suspended until 5 Dec" or "Expected back 13 Dec" with no
    year, so the year is taken from the first fixture on or before which the
    date can fall; without fixtures, no date is inferred.
    """
    match = RETURN_DATE.search(player.get("news") or "")
    kickoffs = [
        _kickoff(f) for f in player.get("upcoming_fixtures", []) if _kickoff(f) is not None
    ]
    if not match or not kickoffs or match.group(2).lower() not in MONTHS:
        return None
    day, month = int(match.group(1)), MONTHS[match.group(2).lower()]
    first = min(kickoffs)
    for year in (first.year, first.year + 1):
        try:
            candidate = date(year, month, day)
        except ValueError:
            return None
        # A return more than ~10 months before the next fixture is next year's date.
        if (first - candidate).days < 300:
            return candidate
    return None


def _kickoff(fixture: dict) -> date | None:
    value = fixture.get("kickoff_time")
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    try:
        return datetime.fromisoformat(str(value)).date()
    except ValueError:
        return None


# FPL suspensions: five yellows before GW19 (one match), ten before GW32 (two).
BAN_THRESHOLDS = ((5, 19, 1), (10, 32, 2))
MAX_BOOKING_RATE = 0.5
# Booking rates regress: a player who reached four yellows did so partly by
# chance, so blend his rate with a typical one (15%) worth ten appearances.
PRIOR_BOOKING_RATE = 0.15
PRIOR_APPEARANCES = 10


def ban_risk(yellows: int, appearances: int, target: int) -> dict | None:
    """One booking from a threshold before its cut-off: the risk to model."""
    for limit, deadline, matches in BAN_THRESHOLDS:
        if target <= deadline and yellows == limit - 1 and appearances > 0:
            return {
                "target": target,
                "deadline": deadline,
                "matches": matches,
                "booking_rate": round(
                    min(
                        MAX_BOOKING_RATE,
                        (yellows + PRIOR_BOOKING_RATE * PRIOR_APPEARANCES) / (appearances + PRIOR_APPEARANCES),
                    ),
                    3,
                ),
                "yellows": yellows,
            }
    return None


def ban_share(player: dict, gameweek: int) -> float:
    """Expected share of a gameweek lost to a yellow-card ban.

    A player one booking short of a threshold, booked in a share q of his
    appearances, is banned for the match after his next booking. Counting
    from the coming gameweek t, he misses t+1 with chance q, t+2 with
    (1 - q) q, and so on; only bookings before the threshold's cut-off count.
    """
    risk = player.get("ban_risk")
    if not risk:
        return 0.0
    k = gameweek - risk["target"]
    if k < 1 or risk["target"] + k - 1 > risk["deadline"]:
        return 0.0
    q = risk["booking_rate"]
    # A two-match ban covers the booking's next two gameweeks.
    return min(1.0, sum(q * (1 - q) ** (k - j - 1) for j in range(risk["matches"]) if k - j >= 1))


def weekly_availability(player: dict, gameweek: int) -> float:
    """Availability for one gameweek: FPL's status, lowered by checked team news.

    A next-round doubt only discounts that round. Later weeks revert to the
    model's usual minutes risk. A confirmed absence persists until a known
    return date, and checked team news can only reduce availability further.
    """
    override = player.get("news_override")
    fpl = {**player, **override["fpl"]} if override else player
    base = min(_fpl_availability(fpl, gameweek), news_factor(player, gameweek))
    return base * (1 - ban_share(player, gameweek))


def _doubt_expired(player: dict, gameweek: int) -> bool:
    """Do not turn a next-round flag into a multiweek absence."""
    if player.get("status") not in ("a", "d") or not available(player):
        return False
    if player["status"] == "a" and player.get("chance_of_playing_next_round") in (None, 100):
        return False
    target = player.get("for_gameweek")
    if target is None:
        # A forecast includes explicit blanks. Prefer its first gameweek to
        # the club's first fixture, which may be after the flagged round.
        points = (player.get("performance") or {}).get("predicted_points")
        target = min(points) if points else min(
            (f["gameweek"] for f in player.get("upcoming_fixtures", [])), default=gameweek
        )
    return gameweek > target


def _fpl_availability(player: dict, gameweek: int) -> float:
    current = availability_risk(player)
    if available(player):
        return 1.0 if _doubt_expired(player, gameweek) else current
    back = return_date(player)
    if back is None:
        return current
    week = [f for f in player.get("upcoming_fixtures", []) if f["gameweek"] == gameweek]
    kickoffs = [_kickoff(f) for f in week]
    if not week or any(k is None for k in kickoffs):
        return current
    return sum(k >= back for k in kickoffs) / len(week)


# Evidence check: a prediction is "unsupported" when it is more than double
# the player's recent per-fixture return with his single best game removed
# (and at least 2 points above it) while his club takes at most 1 point per
# game over its last six. Haul-driven numbers on a struggling team are where
# the model has looked least reliable; such players are not bought.
EVIDENCE_WINDOW = 6
EVIDENCE_MIN_APPEARANCES = 4
EVIDENCE_FACTOR = 2.0
EVIDENCE_MARGIN = 2.0
POOR_CLUB_PPG = 1.0


def club_form(results: dict[int, list[tuple[int, int]]]) -> dict[int, dict]:
    """Last-six league form per club from (goals for, goals against) in order."""
    form = {}
    for team, games in results.items():
        recent = games[-EVIDENCE_WINDOW:]
        points = [3 if f > a else 1 if f == a else 0 for f, a in recent]
        form[team] = {
            "games": len(recent),
            "ppg": round(sum(points) / len(recent), 2) if recent else None,
            "results": "".join("W" if p == 3 else "D" if p == 1 else "L" for p in points),
            "goals_for": sum(f for f, _ in recent),
            "goals_against": sum(a for _, a in recent),
        }
    return form


def evidence_check(player: dict, form: dict | None, gameweek: int) -> dict:
    """Compare the coming week's prediction with recent returns and club form."""
    rows = [
        r for r in sorted(player.get("recent_form", []), key=lambda r: r["gameweek"], reverse=True)
        if r.get("minutes", 0) > 0 and (r.get("fixture_count") or 1) > 0
    ][:EVIDENCE_WINDOW]
    per_fixture = [r["total_points"] / (r.get("fixture_count") or 1) for r in rows]
    predicted = week_score(player, gameweek)
    trimmed = sorted(per_fixture)[:-1]
    recent = round(sum(trimmed) / len(trimmed), 2) if len(per_fixture) >= EVIDENCE_MIN_APPEARANCES else None
    over = recent is not None and predicted > max(EVIDENCE_FACTOR * recent, recent + EVIDENCE_MARGIN)
    poor = bool(form and form.get("ppg") is not None and form["ppg"] <= POOR_CLUB_PPG)
    return {
        "predicted_next": round(predicted, 2),
        "recent_ppg_without_best": recent,
        "over_predicted": over,
        "club_poor_form": poor,
        "supported": not (over and poor),
    }


def availability_risk(player: dict) -> float:
    """Current availability multiplier; doubtful without a percentage is 0.75."""
    if not available(player):
        return 0.0
    chance = player.get("chance_of_playing_next_round")
    return (
        chance / 100
        if chance is not None
        else 0.75
        if player.get("status") == "d"
        else 1.0
    )


def apply_ranking_policy(
    player: dict, policy: dict, prediction: dict | None = None
) -> dict:
    """Keep the experimental estimators inactive until their evaluation gate passes.

    The fallback retains observed form, with doubles normalized and a separate
    adjustment for recent loss of minutes and current availability. These are
    decision safeguards, not evidence of predictive lift. When the learned
    model is selected, its per-gameweek predicted points (doubles summed,
    blanks zero) replace the rating, scaled by current availability.
    """
    profile = performance_profile(player)
    profile["experimental_rating"] = profile["rating"]
    profile["ranking_source"] = policy["selected"]
    if policy["selected"] == "experimental":
        return profile
    if policy["selected"] == "learned" and prediction is not None:
        if prediction["points"] and player.get("for_gameweek") is None:
            player = {**player, "for_gameweek": min(prediction["points"])}
        points = {
            gw: round(max(0.0, value) * weekly_availability(player, gw), 4)
            for gw, value in prediction["points"].items()
        }
        profile["predicted_points"] = points
        profile["p60"] = (
            None if prediction.get("p60") is None else round(prediction["p60"], 3)
        )
        profile["rating"] = points[min(points)] if points else 0.0
        return profile
    profile["rating"] = baseline_rating(player, profile)
    return profile


def baseline_rating(player: dict, profile: dict) -> float:
    """Score observed form using the same minutes adjustment in evaluation and live advice."""
    rows = sorted(
        (r for r in player.get("recent_form", []) if r.get("fixture_count", 1) > 0),
        key=lambda row: row["gameweek"],
        reverse=True,
    )[:5]
    if not rows:
        return profile["rating"]
    weights = [2] + [1] * (len(rows) - 1)
    rating = sum(
        w * float(row["total_points"]) / row.get("fixture_count", 1)
        for w, row in zip(weights, rows)
    ) / sum(weights)
    minutes = profile["minutes_per_fixture"] or 0
    if minutes > 0:
        rating *= min(1, ((profile["recent_minutes"] or 0) + 15) / (minutes + 15))
    return round(max(0, rating) * availability_risk(player), 4)


def week_score(player: dict, gameweek: int) -> float:
    profile = player.get("performance") or performance_profile(player)
    # Learned predictions already include the fixture, doubles and blanks.
    if "predicted_points" in profile:
        return round(profile["predicted_points"].get(gameweek, 0.0), 4)
    # FDR is ordinal: modest adjustments, never an asserted scoring probability.
    factor = sum(
        1 + (3 - (f.get("difficulty") or 3)) * 0.12
        for f in player.get("upcoming_fixtures", [])
        if f["gameweek"] == gameweek
    )
    return round(profile["rating"] * factor, 4)


def reliable_minutes(player: dict, gameweek: int) -> bool:
    """Conservative cover classification, not an appearance probability."""
    profile = player.get("performance") or performance_profile(player)
    return (
        (
            (player.get("status") == "a" and player.get("chance_of_playing_next_round") in (None, 100))
            or (_doubt_expired(player, gameweek) and news_factor(player, gameweek) == 1.0)
        )
        and profile["sample_matches"] >= 3
        and (profile["recent_minutes"] or 0) >= 60
        and week_score(player, gameweek) > 0
    )


def best_lineup(squad: list[dict], gameweek: int) -> dict:
    """Optimize all 15; prefer regular minutes when index differences are small."""
    scores = {p["player_id"]: week_score(p, gameweek) for p in squad}
    reliable = {p["player_id"]: reliable_minutes(p, gameweek) for p in squad}
    groups = {
        position: sorted(p["player_id"] for p in squad if p["position"] == position)
        for position in GOAL_POINTS
    }
    # Keep the best subset for each count of regular players. This retains
    # alternatives within a position without enumerating every full XI.
    selections = {}
    for position, ids in groups.items():
        for n in range(1, len(ids) + 1):
            best = {}
            for ids_subset in combinations(ids, n):
                safe = sum(reliable[i] for i in ids_subset)
                score = sum(scores[i] for i in ids_subset)
                if safe not in best or score > best[safe][0]:
                    best[safe] = (score, safe, ids_subset)
            selections[position, n] = list(best.values())
    choices = []
    for d, m, f in FORMATIONS:
        if any(
            len(groups[pos]) < n
            for pos, n in (("GKP", 1), ("DEF", d), ("MID", m), ("FWD", f))
        ):
            continue
        for parts in product(
            *(
                selections[pos, n]
                for pos, n in (("GKP", 1), ("DEF", d), ("MID", m), ("FWD", f))
            )
        ):
            choices.append(
                (
                    sum(part[0] for part in parts),
                    sum(part[1] for part in parts),
                    (d, m, f),
                    tuple(i for part in parts for i in part[2]),
                )
            )
    if not choices:
        raise ValueError("Cannot select a legal starting XI from this squad.")
    maximum = max(choice[0] for choice in choices)
    close = [choice for choice in choices if choice[0] >= maximum - LINEUP_TIE_MARGIN]
    score, regular, formation, ids = max(
        close, key=lambda choice: (choice[1], choice[0])
    )
    bench = sorted(
        (p for p in squad if p["player_id"] not in ids),
        key=lambda p: (
            p["position"] == "GKP",
            not reliable[p["player_id"]],
            -scores[p["player_id"]],
            p["player_id"],
        ),
    )
    return {
        "gameweek": gameweek,
        "formation": "-".join(map(str, formation)),
        "starters": list(ids),
        "bench": [p["player_id"] for p in bench],
        "score": round(score, 4),
        "regular_starters": regular,
        "selection_note": "Prefer regular minutes over a marginal ranking advantage."
        if maximum - score > 0.0001
        else None,
    }


def automatic_substitutions(
    squad: list[dict], lineup: dict, minutes: dict[int, int]
) -> dict:
    """Resolve known full-gameweek minutes; a one-minute cameo blocks a sub.

    Find the largest legal set of substitutions, preserving bench priority.
    Unreplaced zero-minute players retain their nominal formation slots.
    """
    by_id = {p["player_id"]: p for p in squad}
    starters = list(lineup["starters"])
    subs = []
    keeper = next(i for i in starters if by_id[i]["position"] == "GKP")
    reserve = next(i for i in lineup["bench"] if by_id[i]["position"] == "GKP")
    if minutes.get(keeper, 0) == 0 and minutes.get(reserve, 0) > 0:
        starters[starters.index(keeper)] = reserve
        subs.append({"out": keeper, "in": reserve})
    absent = [
        i for i in starters if by_id[i]["position"] != "GKP" and minutes.get(i, 0) == 0
    ]
    bench = [
        i
        for i in lineup["bench"]
        if by_id[i]["position"] != "GKP" and minutes.get(i, 0) > 0
    ]
    for n in range(min(len(absent), len(bench)), -1, -1):
        for incoming in combinations(bench, n):
            for outgoing in combinations(absent, n):
                updated = [i for i in starters if i not in outgoing] + list(incoming)
                counts = Counter(by_id[i]["position"] for i in updated)
                if (
                    counts["GKP"] == 1
                    and 3 <= counts["DEF"] <= 5
                    and 2 <= counts["MID"] <= 5
                    and 1 <= counts["FWD"] <= 3
                ):
                    return {
                        "scoring_players": [
                            i for i in updated if minutes.get(i, 0) > 0
                        ],
                        "substitutions": subs
                        + [{"out": o, "in": i} for o, i in zip(outgoing, incoming)],
                    }
    raise ValueError("The supplied XI is not a legal formation.")


def lineup_evidence(
    squad: list[dict], gameweek: int, lineup: dict | None = None
) -> dict:
    """Show safe reserve cover for each single absent starter, without xP claims."""
    lineup = dict(lineup or best_lineup(squad, gameweek))
    by_id = {p["player_id"]: p for p in squad}
    regular = {i for i, p in by_id.items() if reliable_minutes(p, gameweek)}
    coverage = []
    for absent in lineup["starters"]:
        minutes = {
            i: 90
            if available(p)
            and week_score(p, gameweek) > 0
            and (i in lineup["starters"] or i in regular)
            else 0
            for i, p in by_id.items()
        }
        minutes[absent] = 0
        resolved = automatic_substitutions(squad, lineup, minutes)
        coverage.append(
            {
                "absent": absent,
                "replacement": next(
                    (s["in"] for s in resolved["substitutions"] if s["out"] == absent),
                    None,
                ),
            }
        )
    lineup["coverage"] = coverage
    lineup["reliable_outfield_bench"] = [
        i for i in lineup["bench"] if i in regular and by_id[i]["position"] != "GKP"
    ]
    lineup["uncovered_starters"] = [
        c["absent"] for c in coverage if c["replacement"] is None
    ]
    lineup["warnings"] = [
        f"{by_id[i]['player']}: check availability and minutes; automatic substitutes only replace zero-minute appearances."
        for i in lineup["starters"]
        if i not in regular
    ]
    if lineup["uncovered_starters"]:
        lineup["warnings"].append(
            "Some starter absences have no reserve with established minutes who preserves a legal formation."
        )
    lineup["coverage_note"] = (
        "Single-absence stress check using available reserves with established minutes; not a probability or a guarantee. Cameos cannot be replaced."
    )
    lineup["fixture_exposure"] = fixture_exposure(
        [by_id[i] for i in lineup["starters"]], gameweek
    )
    lineup["warnings"] += lineup["fixture_exposure"]["warnings"]
    return lineup


# Teammates rise and fall together: one bad result hits every starter in that
# match. Scores are per player and know nothing of this, so the exposure is
# reported beside every lineup (GW14: five starters rode on two shock results).
STACKED_MATCH = 3


def fixture_exposure(starters: list[dict], gameweek: int) -> dict:
    """How many starters depend on each match of the gameweek."""
    matches: dict[tuple, dict] = {}
    for player in starters:
        for fixture in player.get("upcoming_fixtures", []):
            team, opponent = player.get("team"), fixture.get("opponent")
            if fixture["gameweek"] != gameweek or not team or not opponent:
                continue
            home, away = (team, opponent) if fixture.get("was_home") else (opponent, team)
            key = (home, away, str(fixture.get("kickoff_time")))
            match = matches.setdefault(key, {"match": f"{home} v {away}", "starters": []})
            match["starters"].append(player["player"])
    ranked = sorted(matches.values(), key=lambda m: (-len(m["starters"]), m["match"]))
    for match in ranked:
        match["count"] = len(match["starters"])
    top_two = sum(m["count"] for m in ranked[:2])
    warnings = [
        f"{m['count']} starters depend on {m['match']} ({', '.join(m['starters'])}); "
        "one bad result hits them all."
        for m in ranked
        if m["count"] >= STACKED_MATCH
    ]
    return {
        "matches": ranked,
        "starters_in_top_two_matches": top_two,
        "note": "Starters per match. Prefer spreading near-ties across matches; scores do not model this risk.",
        "warnings": warnings,
    }


def captain_order(squad: list[dict], starters: set[int], target: int) -> list[dict]:
    """Rank eligible starters, honouring an optional preference in close calls."""
    captains = sorted(
        (
            p
            for p in squad
            if p["player_id"] in starters and available(p) and week_score(p, target) > 0
        ),
        key=lambda p: (-week_score(p, target), p["player_id"]),
    )
    reliable = [
        p
        for p in captains
        if ((p.get("performance") or {}).get("sample_matches") or 0) >= 3
        and ((p.get("performance") or {}).get("recent_minutes") or 0) >= 60
    ]
    order = reliable if len(reliable) >= 2 else captains
    for p in order:
        if (p.get("preferred_captain") and reliable_minutes(p, target)
                and week_score(order[0], target) - week_score(p, target)
                <= p.get("captain_margin", CAPTAIN_DIFFERENTIAL_MARGIN)):
            return [p, *(other for other in order if other is not p)]
    return order


def differential_picks(
    squad: list[dict], incoming: dict[int, dict], options: list[dict], target: int
) -> dict:
    """Opt-in rank-gain alternatives that cost little predicted score.

    Ownership moves rank, not points: a widely owned player's return barely
    changes a manager's rank. These picks never replace the main decision.
    They only name low-owned options within the existing tie margins, with
    their cost stated, so the manager can choose a calculated risk.
    """

    def owned_pct(player: dict) -> float | None:
        value = player.get("ownership")
        return float(value) if value is not None else None

    eligible = [o for o in options if o["eligible"]]
    transfer = None
    if eligible:
        top = eligible[0]
        close = [
            o
            for o in eligible
            if o["horizon_gain"] >= top["horizon_gain"] - TRANSFER_TIE_MARGIN
            and o.get("ownership") is not None
            and o["ownership"] <= DIFFERENTIAL_OWNERSHIP
        ]
        if close:
            pick = min(close, key=lambda o: (o["ownership"], -o["horizon_gain"]))
            transfer = {
                "player_out": pick["player_out"],
                "player_in": pick["player_in"],
                "ownership": pick["ownership"],
                "horizon_gain": pick["horizon_gain"],
                "cost_vs_top": round(top["horizon_gain"] - pick["horizon_gain"], 3),
                "same_as_top": pick is top,
            }
    # The armband applies after the main recommended move, when there is one.
    if eligible:
        top = eligible[0]
        players = [
            incoming[top["in_id"]] if p["player_id"] == top["out_id"] else p
            for p in squad
        ]
        order = top["captain_candidates"]
    else:
        players = squad
        order = [p["player_id"] for p in captain_order(squad, set(best_lineup(squad, target)["starters"]), target)]
    by_id = {p["player_id"]: p for p in players}
    captain = None
    if order:
        default = by_id[order[0]]
        default_score = week_score(default, target)
        default_owned = owned_pct(default)
        choices = [
            by_id[i]
            for i in order[1:]
            if owned_pct(by_id[i]) is not None
            and owned_pct(by_id[i]) <= DIFFERENTIAL_OWNERSHIP
            and (default_owned is None or owned_pct(by_id[i]) < default_owned)
            and default_score - week_score(by_id[i], target) <= CAPTAIN_DIFFERENTIAL_MARGIN
        ]
        if choices:
            pick = choices[0]
            captain = {
                "player": pick["player"],
                "player_id": pick["player_id"],
                "ownership": owned_pct(pick),
                "predicted": round(week_score(pick, target), 3),
                "default": default["player"],
                "default_ownership": default_owned,
                "default_predicted": round(default_score, 3),
                "expected_cost": round(default_score - week_score(pick, target), 3),
                "requires_transfer": pick["player_id"] not in {p["player_id"] for p in squad},
            }
    return {
        "transfer": transfer,
        "captain": captain,
        "ownership_threshold": DIFFERENTIAL_OWNERSHIP,
        "captain_margin": CAPTAIN_DIFFERENTIAL_MARGIN,
        "policy": "Opt-in rank-gain alternatives. Ownership is the share of FPL managers who own the player (percent). "
        "A differential must be within the transfer tie margin or the captain margin of the main pick; "
        "expected_cost and cost_vs_top are the predicted shortfall it accepts. Never a replacement for the main decision.",
    }


def armband(by_id: dict[int, dict], lineup: dict, gameweek: int) -> float:
    """Count the extra score of the captain the manager would actually be shown."""
    order = captain_order(list(by_id.values()), set(lineup["starters"]), gameweek)
    return week_score(order[0], gameweek) if order else 0.0


def decision_context(
    squad: list[dict], candidates: dict, target: int, bank: int | None
) -> dict:
    """Compare independent moves with rolling and optimizing the existing XI.

    A move's value is the best XI plus the captain's second score, as FPL
    scores it and as squad plans are valued: selling the captain loses his
    armband, and buying a better captain gains one.
    """
    horizon = min(HORIZON, 39 - target)
    baseline = [best_lineup(squad, gw) for gw in range(target, target + horizon)]
    owned = {p["player_id"]: p for p in squad}
    before = [row["score"] + armband(owned, row, row["gameweek"]) for row in baseline]
    baseline_score = sum(before)
    options = []
    compared_candidates = 0
    for pool in candidates.values():
        for incoming in pool:
            profile = incoming["performance"]
            # Unknown and cameo-only candidates remain research, never buys.
            if profile["sample_matches"] < 3 or (profile["recent_minutes"] or 0) < 60:
                continue
            compared_candidates += 1
            for outgoing in squad:
                if not legal_swap(squad, outgoing, incoming, bank):
                    continue
                changed = [
                    incoming if p["player_id"] == outgoing["player_id"] else p
                    for p in squad
                ]
                lineups = [
                    best_lineup(changed, gw) for gw in range(target, target + horizon)
                ]
                after = {p["player_id"]: p for p in changed}
                scores = [lineup["score"] + armband(after, lineup, lineup["gameweek"]) for lineup in lineups]
                gain = sum(scores) - baseline_score
                immediate = scores[0] - before[0]
                # A transfer must clear the opportunity cost of rolling and
                # help the coming XI. Index thresholds are NOT point costs.
                eligible = gain >= MIN_GAIN and immediate >= 0.25
                options.append(
                    {
                        "player_out": outgoing["player"],
                        "player_in": incoming["player"],
                        "out_id": outgoing["player_id"],
                        "in_id": incoming["player_id"],
                        "horizon_gain": round(gain, 3),
                        "next_gameweek_gain": round(immediate, 3),
                        "bank_after": bank
                        + outgoing["selling_price"]
                        - incoming["now_cost"],
                        "eligible": eligible,
                        "lineup": lineup_evidence(changed, target, lineups[0]),
                    }
                )
    options.sort(
        key=lambda option: (
            -option["horizon_gain"],
            -option["next_gameweek_gain"],
            option["out_id"],
            option["in_id"],
        )
    )
    # The gain is an index: tiny differences must not override useful cover.
    eligible = [o for o in options if o["eligible"]]
    if eligible:
        close = [
            o
            for o in eligible
            if o["horizon_gain"] >= eligible[0]["horizon_gain"] - TRANSFER_TIE_MARGIN
        ]
        preferred = max(
            close,
            key=lambda o: (
                len(o["lineup"]["reliable_outfield_bench"]),
                -len(o["lineup"]["uncovered_starters"]),
                o["lineup"]["regular_starters"],
                o["horizon_gain"],
            ),
        )
        options.remove(preferred)
        options.insert(0, preferred)
    compared_options = len(options)
    # Truncate after assessing all legal candidates; retain each outgoing
    # player's best alternative so bench repairs cannot disappear silently.
    retained = options[:24]
    for outgoing in squad:
        best = next((o for o in options if o["out_id"] == outgoing["player_id"]), None)
        if best is not None and best not in retained:
            retained.append(best)
    in_players = {p["player_id"]: p for pool in candidates.values() for p in pool}
    for option in retained:
        incoming = in_players[option["in_id"]]
        option["ownership"] = incoming.get("ownership")
        changed = [
            incoming if p["player_id"] == option["out_id"] else p for p in squad
        ]
        option["captain_candidates"] = [
            p["player_id"]
            for p in captain_order(changed, set(option["lineup"]["starters"]), target)
        ]
    captains = captain_order(squad, set(baseline[0]["starters"]), target)
    learned = any("predicted_points" in p.get("performance", {}) for p in squad)
    return {
        "model_version": MODEL_VERSION,
        "score_units": "learned predicted points per gameweek (passed the evaluation gate; not a guarantee)"
        if learned
        else "heuristic index; not expected points",
        "horizon": horizon,
        "minimum_horizon_gain": MIN_GAIN,
        "baseline": baseline,
        "lineup": lineup_evidence(squad, target, baseline[0]),
        "captain_candidates": [p["player_id"] for p in captains],
        "transfer_options": retained,
        "differential": differential_picks(squad, in_players, retained, target),
        "compared_candidates": compared_candidates,
        "compared_options": compared_options,
        "lineup_tie_margin": LINEUP_TIE_MARGIN,
        "transfer_tie_margin": TRANSFER_TIE_MARGIN,
        "action": "consider_transfer"
        if any(o["eligible"] for o in options)
        else "roll",
        "reason": "Compare eligible options with rolling the free transfer; keep your squad when gains are marginal.",
        "policy": "Compare all 15 players and all legal candidates before truncation. Prefer established minutes and usable reserve cover when ranking gains are marginal. Require a material multiweek gain and an immediate improvement. No hits.",
    }
