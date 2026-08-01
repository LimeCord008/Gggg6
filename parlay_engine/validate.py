"""Ticket validation + placement — rules enforced here, never trusted to Claude.

Legal leg types come from the sport adapter, so "no moneyline ever lands in a
TOTALS ticket" holds per sport rather than against one global constant.
"""

import math
import uuid

from . import bankroll
from .config import MAX_LEGS_PER_GAME
from .execution import ADAPTER
from .staking import stake_for
from .telegram import tg_send
from .utils import log_row, now_iso

_CONTRA = {("GTO", "GTU"), ("YRFI", "NRFI"), ("F1O", "NRFI"), ("F1O", "F1U"),
           ("GTU", "F1O"), ("GTU", "TTO"), ("P1O", "P1U"), ("GTU", "P1O")}

_CARRY = ("player_id", "line", "lam", "side", "sigma", "odds_src", "edge")


def contradictory(a, b):
    t1, t2 = a["type"], b["type"]
    if (t1, t2) in _CONTRA or (t2, t1) in _CONTRA:
        return True
    if {t1, t2} == {"TTO", "TTU"} and a.get("side") == b.get("side"):
        return True
    return False


def validate_and_place(proposals, by_id, tickets, family, cap, window,
                       legs_rng, sport):
    """sport is a SportAdapter. Returns the number of tickets actually placed."""
    allowed = sport.legal_types(family)
    placed = 0
    for tk in proposals[:cap]:
        legs = [by_id[i] for i in tk.get("leg_ids", []) if i in by_id]
        seen_game, clean = {}, []
        for L in legs:
            if L["type"] not in allowed:      # e.g. an ML smuggled into TOTALS
                log_row("REJECT_LEG", f'{L["id"]} not allowed in {family}')
                continue
            pkc = seen_game.setdefault(L["game_pk"], [])
            if len(pkc) >= MAX_LEGS_PER_GAME:
                continue
            if any(contradictory(a, L) for a in pkc):
                continue
            pkc.append(L); clean.append(L)
        if not (legs_rng[0] <= len(clean) <= legs_rng[1]):
            log_row("STAND_DOWN", tk.get("name", "?"), f"{len(clean)} legs"); continue
        combined = round(math.prod(L["odds"] for L in clean), 1)
        if not (window[0] <= combined <= window[1]):
            log_row("STAND_DOWN", tk.get("name", "?"), f"{combined}x off window")
            continue

        if bankroll.limit_breached():
            log_row("STAND_DOWN", tk.get("name", "?"), "daily loss limit")
            continue
        stake = stake_for(clean, combined, bankroll.balance())
        if stake <= 0:
            log_row("STAND_DOWN", tk.get("name", "?"), "no edge at these prices")
            continue

        ticket = {"id": str(uuid.uuid4())[:8], "sport": sport.key,
                  "family": family,
                  "name": tk.get("name", f"{family[0]}{placed+1}"),
                  "ts": now_iso(), "stake": stake, "combined": combined,
                  "potential": round(stake * combined, 2),
                  "legs": [{**{k: L[k] for k in ("id", "type", "pick", "game",
                                                 "game_pk", "p", "odds")},
                            **{k: L[k] for k in _CARRY if k in L},
                            "status": "PENDING"} for L in clean],
                  "status": "OPEN", "value": stake, "peak": stake,
                  "rationale": tk.get("rationale", "")}
        ADAPTER.place(ticket)
        bankroll.debit(stake, ticket["name"])
        tickets.append(ticket)
        placed += 1
        legs_txt = "\n".join(f'  • {L["pick"]} ({L["odds"]}) — {L["game"]}'
                             for L in ticket["legs"])
        tg_send(f'🎟 [{sport.name}] {family} "{ticket["name"]}" — {combined}x '
                f'(${stake:.2f} → ${ticket["potential"]:.2f})\n{legs_txt}\n'
                f'{ticket["rationale"]}')
        print(f'  placed {sport.key} {family} "{ticket["name"]}" '
              f'{combined}x, {len(clean)} legs, ${stake:.2f}')
    return placed
