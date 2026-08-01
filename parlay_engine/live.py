"""Live leg settlement, ticket valuation, rug-pull monitor, CRUNCH scanner.

settle_leg decides WON/LOST from game state (shared with the offline grader);
update_leg adds the in-play probability estimates on top of it.
"""

import math
import uuid

from .config import (CASHOUT_HAIRCUT, CASHOUT_MULT, CRUNCH_INNINGS,
                     CRUNCH_LEGS, CRUNCH_MAX_DIFF, CRUNCH_MAX_PER_DAY,
                     CRUNCH_ODDS, STAKE, STATE_FILE, TICKETS_FILE,
                     TRAIL_ARM_MULT, TRAIL_PCT)
from .data_mlb import boxscore, schedule_today
from .execution import ADAPTER
from .telegram import tg_send
from .utils import implied_odds, log_row, now_iso, p_over, save_json

from datetime import datetime


def _game_ctx(game):
    ls = game.get("linescore", {}) or {}
    inning = ls.get("currentInning", 0)
    innings = ls.get("innings", [])
    fi = innings[0] if innings else {}
    first_done = fi.get("home", {}).get("runs") is not None and inning >= 2
    runs_first = ((fi.get("home", {}) or {}).get("runs", 0) or 0) + \
                 ((fi.get("away", {}) or {}).get("runs", 0) or 0) if first_done else None
    return {"state": game["status"]["abstractGameState"],
            "inning": inning,
            "th": (ls.get("teams", {}).get("home", {}) or {}).get("runs", 0),
            "ta": (ls.get("teams", {}).get("away", {}) or {}).get("runs", 0),
            "home_name": game["teams"]["home"]["team"]["name"],
            "first_done": first_done, "runs_first": runs_first}


def _player_stat(L, game_pk, box_cache):
    if game_pk not in box_cache:
        try:
            box_cache[game_pk] = boxscore(game_pk)
        except Exception:
            return None
    stat = None
    for side in ("home", "away"):
        pdata = box_cache[game_pk]["teams"][side]["players"].get(
            f'ID{L.get("player_id")}')
        if pdata:
            stat = pdata.get("stats", {})
    return stat


def settle_leg(L, game, box_cache):
    """Resolve a leg to WON/LOST where the outcome is already decided.
    Returns True when the leg is settled."""
    c = _game_ctx(game)
    t = L["type"]

    if t == "ML":
        if c["state"] == "Final":
            team_is_home = c["home_name"] in L["pick"]
            L["status"] = "WON" if (c["th"] > c["ta"]) == team_is_home else "LOST"

    elif t in ("NRFI", "YRFI"):
        if c["first_done"]:
            ran = c["runs_first"] > 0
            L["status"] = ("WON" if ran else "LOST") if t == "YRFI" \
                          else ("LOST" if ran else "WON")

    elif t in ("F1O", "F1U"):
        if c["first_done"]:
            over = c["runs_first"] > L["line"]
            L["status"] = ("WON" if over else "LOST") if t == "F1O" \
                          else ("LOST" if over else "WON")

    elif t in ("GTO", "GTU"):
        total = c["th"] + c["ta"]
        if t == "GTO" and total > L["line"]:
            L["status"] = "WON"
        elif t == "GTU" and total > L["line"]:
            L["status"] = "LOST"
        elif c["state"] == "Final":
            L["status"] = "WON" if (t == "GTU") == (total < L["line"]) else "LOST"

    elif t in ("TTO", "TTU"):
        runs = c["th"] if L.get("side") == "home" else c["ta"]
        if t == "TTO" and runs > L["line"]:
            L["status"] = "WON"
        elif t == "TTU" and runs > L["line"]:
            L["status"] = "LOST"
        elif c["state"] == "Final":
            L["status"] = "WON" if (t == "TTU") == (runs < L["line"]) else "LOST"

    elif t in ("HR", "K"):
        if c["state"] not in ("Live", "Final"):
            return False
        stat = _player_stat(L, game["gamePk"], box_cache)
        if stat is None:
            return False
        if t == "HR":
            hrs = int((stat.get("batting", {}) or {}).get("homeRuns", 0) or 0)
            if hrs > 0:
                L["status"] = "WON"
            elif c["state"] == "Final":
                L["status"] = "LOST"
        else:
            ks = int((stat.get("pitching", {}) or {}).get("strikeOuts", 0) or 0)
            if ks > L["line"]:
                L["status"] = "WON"
            elif c["state"] == "Final":
                L["status"] = "LOST"

    return L["status"] in ("WON", "LOST")


def _ml_live_prob(my, opp, inning):
    return max(0.03, min(0.97, 0.5 + (my - opp) * 0.08 * (1 + inning / 9)))


def update_leg(L, game, box_cache):
    """Settle the leg if decided; otherwise refresh its in-play probability."""
    if settle_leg(L, game, box_cache):
        return
    c = _game_ctx(game)
    if c["state"] != "Live":
        return
    t, inning = L["type"], c["inning"]

    if t == "ML":
        team_is_home = c["home_name"] in L["pick"]
        my, opp = (c["th"], c["ta"]) if team_is_home else (c["ta"], c["th"])
        L["p_now"] = _ml_live_prob(my, opp, inning)

    elif t in ("GTO", "GTU"):
        total = c["th"] + c["ta"]
        lam_rem = L.get("lam", 8.8) * max(0.0, (9 - inning) / 9)
        po = p_over(L["line"] - total, lam_rem)
        L["p_now"] = po if t == "GTO" else 1 - po

    elif t in ("TTO", "TTU"):
        runs = c["th"] if L.get("side") == "home" else c["ta"]
        lam_rem = L.get("lam", 4.4) * max(0.0, (9 - inning) / 9)
        po = p_over(L["line"] - runs, lam_rem)
        L["p_now"] = po if t == "TTO" else 1 - po

    elif t == "HR":
        if _player_stat(L, game["gamePk"], box_cache) is None:
            return
        L["p_now"] = max(0.01, L["p"] * max(0.0, (9 - inning) / 9))

    elif t == "K":
        stat = _player_stat(L, game["gamePk"], box_cache)
        if stat is None:
            return
        ks = int((stat.get("pitching", {}) or {}).get("strikeOuts", 0) or 0)
        L["p_now"] = max(0.02, min(0.95, L["p"] + 0.06 * (ks - inning * 0.7)))


def ticket_value(t):
    v = t["stake"]
    for L in t["legs"]:
        if L["status"] == "LOST":
            return 0.0
        v *= L["odds"] if L["status"] == "WON" else L.get("p_now", L["p"]) * L["odds"]
    return round(v, 2)


# ====================================================================
# CRUNCH-TIME SCANNER — live, innings 5-9, close games only
# ====================================================================

def crunch_scan(tickets, games_by_pk, state):
    today = datetime.now().strftime("%Y-%m-%d")
    if state.get("crunch_date") != today:
        state["crunch_date"], state["crunch_count"] = today, 0
    if state["crunch_count"] >= CRUNCH_MAX_PER_DAY:
        return
    used = {L["game_pk"] for t in tickets if t["status"] == "OPEN"
            and t["family"] == "CRUNCH" for L in t["legs"]}
    legs = []
    for pk, g in games_by_pk.items():
        if pk in used or g["status"]["abstractGameState"] != "Live":
            continue
        ls = g.get("linescore", {}) or {}
        inning = ls.get("currentInning", 0)
        if not (CRUNCH_INNINGS[0] <= inning <= CRUNCH_INNINGS[1]):
            continue
        th = (ls.get("teams", {}).get("home", {}) or {}).get("runs", 0)
        ta = (ls.get("teams", {}).get("away", {}) or {}).get("runs", 0)
        if abs(th - ta) > CRUNCH_MAX_DIFF:
            continue
        home, away = g["teams"]["home"]["team"]["name"], g["teams"]["away"]["team"]["name"]
        leader = home if th > ta else away if ta > th else home  # tie -> home edge
        my, opp = (th, ta) if leader == home else (ta, th)
        p = max(0.03, min(0.97, 0.5 + (my - opp) * 0.08 * (1 + inning / 9)))
        legs.append({"id": f"CR{pk}", "type": "ML", "game_pk": pk,
                     "pick": f"{leader} ML (live)", "game": f"{away} @ {home}",
                     "p": round(p, 3), "odds": implied_odds(p, 1.06),
                     "odds_src": "model",
                     "why": f"inning {inning}, {my}-{opp}"})
    if len(legs) < CRUNCH_LEGS[0]:
        return
    legs = sorted(legs, key=lambda L: -L["p"])[:CRUNCH_LEGS[1]]
    while len(legs) >= CRUNCH_LEGS[0]:
        combined = round(math.prod(L["odds"] for L in legs), 2)
        if CRUNCH_ODDS[0] <= combined <= CRUNCH_ODDS[1]:
            break
        legs = legs[:-1]   # trim the weakest leg until window fits
    else:
        return
    combined = round(math.prod(L["odds"] for L in legs), 2)
    if not (CRUNCH_ODDS[0] <= combined <= CRUNCH_ODDS[1]):
        log_row("STAND_DOWN", "CRUNCH", f"{combined}x off window"); return
    ticket = {"id": str(uuid.uuid4())[:8], "family": "CRUNCH",
              "name": f"CRUNCH-{state['crunch_count']+1}", "ts": now_iso(),
              "stake": STAKE, "combined": combined,
              "potential": round(STAKE * combined, 2),
              "legs": [{**L, "status": "PENDING"} for L in legs],
              "status": "OPEN", "value": STAKE, "peak": STAKE,
              "rationale": "close late games — leaders parlayed"}
    ADAPTER.place(ticket)
    tickets.append(ticket)
    state["crunch_count"] += 1
    save_json(STATE_FILE, state)
    legs_txt = "\n".join(f'  • {L["pick"]} ({L["odds"]}) — {L["why"]}'
                         for L in legs)
    tg_send(f'⚡ CRUNCH ticket — {combined}x '
            f'(${STAKE:.2f} → ${ticket["potential"]:.2f})\n{legs_txt}')
    print(f"  ⚡ crunch ticket placed {combined}x, {len(legs)} legs")


# ====================================================================
# MONITOR TICK — leg updates, dead/hit detection, rug-pull cash-outs
# ====================================================================

def monitor_tick(tickets, state):
    try:
        games_by_pk = {g["gamePk"]: g for g in schedule_today()}
    except Exception:
        return
    crunch_scan(tickets, games_by_pk, state)

    box_cache = {}
    for t in [t for t in tickets if t["status"] == "OPEN"]:
        for L in t["legs"]:
            if L["status"] == "PENDING" and L["game_pk"] in games_by_pk:
                update_leg(L, games_by_pk[L["game_pk"]], box_cache)

        if any(L["status"] == "LOST" for L in t["legs"]):
            t["status"], t["value"] = "DEAD", 0.0
            log_row("DEAD", t["name"])
            tg_send(f'💀 "{t["name"]}" dead — a leg lost.')
            continue
        if all(L["status"] == "WON" for L in t["legs"]):
            t["status"], t["value"] = "WON_FULL", t["potential"]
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
            t["status"], t["cashed"] = "CASHED", payout
            tg_send(f'💰 RUG PULL "{t["name"]}": cashed ${payout:.2f} ({cash})')
    save_json(TICKETS_FILE, tickets)
