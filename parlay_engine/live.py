"""Live monitoring: leg updates, ticket valuation, rug-pull cash-outs, CRUNCH.

All sport-specific reads go through the adapter, so this module is the same
code whether it is watching a baseball inning or a hockey third period.
"""

import math
import uuid
from datetime import datetime

from . import bankroll
from .config import (CASHOUT_HAIRCUT, CASHOUT_MULT, STATE_FILE, TICKETS_FILE,
                     TRAIL_ARM_MULT, TRAIL_PCT)
from .execution import ADAPTER
from .sports import enabled_adapters, get_adapter
from .staking import stake_for
from .telegram import tg_send
from .utils import implied_odds, log_row, now_iso, save_json

DEFAULT_SPORT = "mlb"      # tickets written before multi-sport support


def ticket_sport(t):
    return get_adapter(t.get("sport", DEFAULT_SPORT))


def ticket_value(t):
    v = t["stake"]
    for L in t["legs"]:
        if L["status"] == "LOST":
            return 0.0
        v *= L["odds"] if L["status"] == "WON" else L.get("p_now", L["p"]) * L["odds"]
    return round(v, 2)


# ====================================================================
# CRUNCH-TIME SCANNER — live, late periods, close games only
# ====================================================================

def _crunch_state(state, sport):
    node = state.setdefault("crunch", {}).setdefault(sport.key,
                                                     {"date": "", "count": 0})
    today = datetime.now().strftime("%Y-%m-%d")
    if node["date"] != today:
        node["date"], node["count"] = today, 0
    return node


def crunch_scan(tickets, sport, games_by_pk, state):
    node = _crunch_state(state, sport)
    if node["count"] >= sport.crunch_max_per_day:
        return
    if bankroll.limit_breached():
        return
    used = {L["game_pk"] for t in tickets if t["status"] == "OPEN"
            and t["family"] == "CRUNCH" for L in t["legs"]}
    lo, hi = sport.crunch_periods
    legs = []
    for pk, g in games_by_pk.items():
        if pk in used:
            continue
        ctx = sport.game_ctx(g)
        if ctx["state"] != "Live" or not (lo <= ctx["period"] <= hi):
            continue
        th, ta = ctx["home_score"], ctx["away_score"]
        if abs(th - ta) > sport.crunch_max_diff:
            continue
        leader = (ctx["home_name"] if th >= ta else ctx["away_name"])
        my, opp = (th, ta) if leader == ctx["home_name"] else (ta, th)
        p = sport.live_win_prob(my, opp, ctx)
        legs.append({"id": f"CR{pk}", "type": "ML", "game_pk": pk,
                     "pick": f"{leader} ML (live)",
                     "game": f'{ctx["away_name"]} @ {ctx["home_name"]}',
                     "p": round(p, 3), "odds": implied_odds(p, 1.06),
                     "odds_src": "model",
                     "why": f'period {ctx["period"]}, {my}-{opp}'})

    min_legs, max_legs = sport.crunch_legs
    if len(legs) < min_legs:
        return
    legs = sorted(legs, key=lambda L: -L["p"])[:max_legs]
    win_lo, win_hi = sport.crunch_odds
    while len(legs) >= min_legs:
        combined = round(math.prod(L["odds"] for L in legs), 2)
        if win_lo <= combined <= win_hi:
            break
        legs = legs[:-1]   # trim the weakest leg until the window fits
    else:
        return
    combined = round(math.prod(L["odds"] for L in legs), 2)
    if not (win_lo <= combined <= win_hi):
        log_row("STAND_DOWN", f"CRUNCH {sport.key}", f"{combined}x off window")
        return

    stake = stake_for(legs, combined, bankroll.balance())
    if stake <= 0:
        return
    ticket = {"id": str(uuid.uuid4())[:8], "sport": sport.key,
              "family": "CRUNCH", "name": f'CRUNCH-{sport.key}-{node["count"]+1}',
              "ts": now_iso(), "stake": stake, "combined": combined,
              "potential": round(stake * combined, 2),
              "legs": [{**L, "status": "PENDING"} for L in legs],
              "status": "OPEN", "value": stake, "peak": stake,
              "rationale": "close late games — leaders parlayed"}
    ADAPTER.place(ticket)
    bankroll.debit(stake, ticket["name"])
    tickets.append(ticket)
    node["count"] += 1
    save_json(STATE_FILE, state)
    legs_txt = "\n".join(f'  • {L["pick"]} ({L["odds"]}) — {L["why"]}' for L in legs)
    tg_send(f'⚡ [{sport.name}] CRUNCH — {combined}x '
            f'(${stake:.2f} → ${ticket["potential"]:.2f})\n{legs_txt}')
    print(f"  ⚡ crunch ticket placed {sport.key} {combined}x, {len(legs)} legs")


# ====================================================================
# MONITOR TICK
# ====================================================================

def monitor_tick(tickets, state):
    games, boxes = {}, {}
    for sport in enabled_adapters():
        try:
            games[sport.key] = {sport.game_id(g): g for g in sport.schedule()}
        except Exception as e:
            log_row("MONITOR", f"{sport.key} schedule failed: {e}")
            games[sport.key] = {}
        boxes[sport.key] = {}
        crunch_scan(tickets, sport, games[sport.key], state)

    for t in [t for t in tickets if t["status"] == "OPEN"]:
        try:
            sport = ticket_sport(t)
        except KeyError:
            continue
        by_pk = games.get(sport.key, {})
        box_cache = boxes.setdefault(sport.key, {})
        for L in t["legs"]:
            if L["status"] == "PENDING" and L["game_pk"] in by_pk:
                sport.update_leg(L, by_pk[L["game_pk"]], box_cache)

        if any(L["status"] == "LOST" for L in t["legs"]):
            t["status"], t["value"] = "DEAD", 0.0
            bankroll.credit(0.0, t["name"])
            log_row("DEAD", t["name"])
            tg_send(f'💀 "{t["name"]}" dead — a leg lost.')
            continue
        if all(L["status"] == "WON" for L in t["legs"]):
            t["status"], t["value"] = "WON_FULL", t["potential"]
            bankroll.credit(t["potential"], t["name"])
            log_row("WON_FULL", t["name"], f'${t["potential"]:.2f}')
            tg_send(f'🚀🚀 "{t["name"]}" HIT IN FULL: ${t["potential"]:.2f} '
                    f'on ${t["stake"]:.2f}')
            continue

        v = ticket_value(t)
        t["value"] = v
        t["peak"] = max(t.get("peak", t["stake"]), v)
        cash = None
        if v >= CASHOUT_MULT * t["stake"]:
            cash = f"hit {v/t['stake']:.1f}x stake"
        elif t["peak"] >= TRAIL_ARM_MULT * t["stake"] and v <= t["peak"] * (1 - TRAIL_PCT):
            cash = f"trailed {TRAIL_PCT:.0%} off peak ${t['peak']:.2f}"
        if cash:
            payout = round(v * CASHOUT_HAIRCUT, 2)
            ADAPTER.cash_out(t, payout)
            bankroll.credit(payout, t["name"])
            t["status"], t["cashed"] = "CASHED", payout
            tg_send(f'💰 RUG PULL "{t["name"]}": cashed ${payout:.2f} ({cash})')
    save_json(TICKETS_FILE, tickets)
