"""Planning inputs: the squad you start from and every candidate's weeks ahead.

Expected points are the phase 2 forecasts times each week's playing chance.
The spread comes from the phase 3 simulation of the same weeks. Draws are
joint within each match, so plans are re-scored with the real correlation
between teammates and opponents. Prices are in tenths of a million, as FPL
stores them.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime

import numpy as np
import pandas as pd

from fpl_nexus.advisor.context import chip_window
from fpl_nexus.advisor.model import weekly_availability
from fpl_nexus.advisor.rules import CHIPS, MAX_FREE_TRANSFERS

POSITIONS = {1: "GKP", 2: "DEF", 3: "MID", 4: "FWD"}
CHIP_NAMES = {"wildcard": "Wildcard", "freehit": "Free Hit", "bboost": "Bench Boost", "3xc": "Triple Captain"}
# Candidates per position: the best by expected points over the horizon, half
# as many by upside (mean plus spread), and cheap regulars that make a squad
# affordable. Owned players are always in.
POOL_SIZE = {1: 10, 2: 30, 3: 30, 4: 18}
POOL_CHEAPEST = 4
REGULAR_POINTS = 2.0   # weekly expected points of a "cheap regular"
RANK_DECAY = 0.9       # later weeks count less when ranking candidates

PLAYER_INFO = """
    select p.code, p.status, p.news, p.chance_of_playing_next_round, own.selected
    from players p
    left join lateral (
        select s.selected from player_gameweek_stats s
        where s.season = p.season and s.player_code = p.code and s.selected is not null
        order by s.gameweek desc limit 1
    ) own on true
    where p.season = %s
"""


@dataclass
class Start:
    """Where the plan starts: the confirmed squad, bank, transfers and chips."""

    gameweek: int
    squad: list[int]            # FPL player ids, slot order 1-15
    selling: dict[int, int]     # selling price per owned player id
    bank: int
    free_transfers: int
    chips: dict[str, int]       # unused chip -> last gameweek it can be played
    active_chip: str | None = None
    notes: list[str] = field(default_factory=list)


@dataclass
class Problem:
    """The candidate pool as arrays, one entry per player, over weeks `weeks`."""

    weeks: list[int]
    start: Start
    player_id: np.ndarray
    name: list[str]
    position: np.ndarray        # 1 GKP, 2 DEF, 3 MID, 4 FWD
    club: np.ndarray
    price: np.ndarray           # cost to buy now
    sell: np.ndarray            # value when sold: selling price if owned at the start
    owned: np.ndarray           # in the starting squad
    ownership: np.ndarray       # % of managers (0 when unknown)
    mean: np.ndarray            # (players, weeks) expected points with availability
    sd: np.ndarray              # (players, weeks) simulated spread
    matches: dict[int, list[list[int]]] = field(default_factory=dict)   # week -> players per match
    points: np.ndarray | None = None    # (players, weeks, draws) simulated points
    played: np.ndarray | None = None    # (players, weeks, draws) any minutes that week
    club_name: dict = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    forecast_inputs: dict = field(default_factory=dict)

    def __len__(self) -> int:
        return len(self.player_id)

    def index(self, player_id: int) -> int:
        return int(np.flatnonzero(self.player_id == player_id)[0])


def start_from_state(state: dict, target: int, free_transfers: int | None = None,
                     bank: int | None = None) -> Start:
    """The advisor's state file as a plan start for gameweek `target`.

    A state saved for the gameweek before (its deadline now passed) rolls
    forward on the assumption that nothing changed since: one more free
    transfer, capped at five. Anything older needs the counts given.
    """
    picks = sorted(state["picks"], key=lambda p: p["position"])
    squad = [int(p["element"]) for p in picks]
    if len(set(squad)) != 15:
        raise ValueError("The state must list 15 distinct players.")
    selling = {int(p["element"]): int(p["selling_price"]) for p in picks}
    transfers = state.get("transfers") or {}
    saved_for = int(state["for_gameweek"])
    active = state.get("active_chip")
    notes = []
    if saved_for == target - 1 and active in ("wildcard", "freehit"):
        raise ValueError(f"The state is for GW{saved_for} with a {CHIP_NAMES[active]} active; refresh it.")
    if free_transfers is None:
        limit, made = transfers.get("limit"), transfers.get("made", 0)
        if limit is None:
            raise ValueError("The state has no transfer limit; give the free transfers.")
        if saved_for == target:
            free_transfers = max(limit - made, 0)
        elif saved_for == target - 1:
            free_transfers = min(MAX_FREE_TRANSFERS, max(limit - made, 0) + 1)
            notes.append(f"The state is for GW{saved_for}: assuming no moves since, {free_transfers} free "
                         f"transfers for GW{target}. Confirm in the app.")
        else:
            raise ValueError(f"The state is for GW{saved_for}; give the free transfers and bank for GW{target}.")
    if saved_for != target:
        active = None
    if not 0 <= free_transfers <= MAX_FREE_TRANSFERS:
        raise ValueError(f"Free transfers must be between 0 and {MAX_FREE_TRANSFERS}.")
    bank = int(transfers.get("bank", 0) if bank is None else bank)
    chips = {}
    for chip in state.get("available_chips") or []:
        if chip not in CHIPS:
            raise ValueError(f"Unknown chip {chip!r}.")
        chips[chip] = chip_window(target)
    return Start(target, squad, selling, bank, int(free_transfers), chips, active, notes)


def entry_availability(entries: pd.DataFrame, frame: pd.DataFrame, info: dict) -> np.ndarray:
    """Each fixture's playing chance by the advisor's weekly rule.

    FPL's flag applies to every week unless the news gives a return date,
    when fixtures from that date on count as available.
    """
    kickoffs: dict = {}
    for row, gameweek, kickoff in zip(entries.index, entries["gameweek"], entries["kickoff"]):
        moment = datetime.fromtimestamp(float(kickoff) * 86400, UTC).isoformat()
        kickoffs.setdefault(row, []).append({"gameweek": int(gameweek), "kickoff_time": moment})
    cache: dict = {}
    chance = np.ones(len(entries))
    for k, (row, gameweek) in enumerate(zip(entries.index, entries["gameweek"])):
        key = (row, int(gameweek))
        if key not in cache:
            status, news, playing, _ = info.get(int(frame.loc[row, "player_code"]), ("a", None, None, None))
            player = {"status": status or "a", "news": news, "chance_of_playing_next_round": playing,
                      "upcoming_fixtures": kickoffs[row]}
            cache[key] = weekly_availability(player, int(gameweek))
        chance[k] = cache[key]
    return chance


def per_week(entries: pd.DataFrame, rows: np.ndarray, weeks: list[int], values: np.ndarray,
             reduce: str = "sum") -> np.ndarray:
    """Entry values (entries, ...) gathered to (rows, weeks, ...): doubles add up."""
    location = {row: i for i, row in enumerate(rows)}
    shape = (len(rows), len(weeks), *values.shape[1:])
    out = np.zeros(shape, dtype=bool if reduce == "any" else values.dtype)
    for k, (row, gameweek) in enumerate(zip(entries.index, entries["gameweek"])):
        i, t = location[row], int(gameweek) - weeks[0]
        if reduce == "any":
            out[i, t] |= values[k]
        else:
            out[i, t] += values[k]
    return out


def select_pool(position: np.ndarray, price: np.ndarray, mean: np.ndarray, sd: np.ndarray,
                owned: np.ndarray) -> np.ndarray:
    """Row numbers of the candidates (owned players included), sorted."""
    weight = RANK_DECAY ** np.arange(mean.shape[1])
    score, upside = mean @ weight, (mean + sd) @ weight
    keep = set(np.flatnonzero(owned))
    for code, size in POOL_SIZE.items():
        rows = np.flatnonzero(position == code)
        keep |= set(rows[np.argsort(-score[rows], kind="stable")[:size]])
        keep |= set(rows[np.argsort(-upside[rows], kind="stable")[:size // 2]])
        regular = rows[mean[rows].mean(axis=1) >= REGULAR_POINTS]
        keep |= set(regular[np.argsort(price[regular], kind="stable")[:POOL_CHEAPEST]])
    return np.array(sorted(keep))


def load(conn, state: dict, horizon: int, sims: int, seed: int = 0, free_transfers: int | None = None,
         bank: int | None = None) -> Problem:
    """Forecasts and simulated draws for the open deadline and `horizon - 1` weeks after.

    `state` is the advisor's state file (squad, selling prices, bank, chips).
    """
    from fpl_nexus.models import nexus
    from fpl_nexus.models.components import expected_points
    from fpl_nexus.simulate import bps, engine
    from fpl_nexus.simulate.report import apply_availability

    saved, state = state, nexus.upcoming(conn, horizon=horizon)
    if state["target"] is None:
        raise ValueError("No open deadline: nothing to plan.")
    if saved.get("season") not in (None, state["season"]):
        raise ValueError(f"The state is for {saved['season']}, the warehouse season is {state['season']}.")
    start = start_from_state(saved, state["target"], free_transfers, bank)
    weeks = list(range(state["target"], state["last"] + 1))
    inputs, frame = state["inputs"], state["players"]
    entries = inputs.entries
    info = {int(code): (status, news, playing, selected) for code, status, news, playing, selected
            in conn.execute(PLAYER_INFO, (state["season"],)).fetchall()}
    chance = entry_availability(entries, frame, info)
    expected = expected_points(entries, inputs.rates, inputs.minutes, inputs.prior, inputs.rules)["points"]
    params = apply_availability(engine.parameters(inputs, bps.fit(state["rows"], state["now"])), chance)
    draws = engine.simulate(params, sims, inputs.rules, seed=seed)

    rows = frame.index.to_numpy()
    mean = per_week(entries, rows, weeks, expected.to_numpy() * chance)
    points = per_week(entries, rows, weeks, draws["points"])
    played = per_week(entries, rows, weeks, draws["minutes"] > 0, reduce="any")
    by_id = {int(pid): i for i, pid in enumerate(frame["player_id"])}
    missing = [pid for pid in start.squad if pid not in by_id]
    if missing:
        raise ValueError(f"Owned players {missing} are not in this season's player list.")
    owned = np.zeros(len(rows), dtype=bool)
    owned[[by_id[pid] for pid in start.squad]] = True
    position = frame["position"].to_numpy().astype(int)
    price = frame["now_cost"].to_numpy().astype(int)
    pool = select_pool(position, price, mean, points.std(axis=2), owned)

    codes = frame["player_code"].to_numpy()[pool]
    sell = price[pool].copy()
    ids = frame["player_id"].to_numpy()[pool].astype(int)
    for k, pid in enumerate(ids):
        if pid in start.selling:
            sell[k] = start.selling[pid]
    location = {row: k for k, row in enumerate(rows[pool])}
    matches: dict[int, dict[int, list[int]]] = {}
    for row, gameweek, fixture in zip(entries.index, entries["gameweek"], entries["fixture"]):
        if row in location:
            group = matches.setdefault(int(gameweek) - weeks[0], {}).setdefault(int(fixture), [])
            group.append(location[row])
    names = conn.execute("select code, short_name from teams where season = %s", (state["season"],)).fetchall()
    return Problem(
        weeks=weeks, start=start, player_id=ids, name=frame["name"].to_numpy()[pool].tolist(),
        position=position[pool], club=frame["club"].to_numpy()[pool].astype(int), price=price[pool], sell=sell,
        owned=owned[pool], ownership=np.array([float(info.get(int(c), (0, 0, 0, None))[3] or 0) for c in codes]),
        mean=mean[pool], sd=points[pool].std(axis=2), points=points[pool], played=played[pool],
        matches={t: [sorted(set(g)) for g in groups.values()] for t, groups in matches.items()},
        club_name={int(code): name for code, name in names},
        notes=[f"Forecasts use results through GW{state['trained_through']}."],
        forecast_inputs={key: state[key] for key in ("odds_mode", "fixtures", "configuration")}
        | {"information_cutoff": state["information_cutoff"].isoformat()},
    )
