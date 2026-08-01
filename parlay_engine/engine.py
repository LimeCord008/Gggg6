"""Slate build, kill switch, and the main monitor loop."""

import signal
import sys
import time
from datetime import datetime, timezone

from . import bankroll
from .architect import claude_build
from .config import (LEGS_MAX, LEGS_MIN, MAX_MAIN_TICKETS, MAX_TOTALS_TICKETS,
                     MONITOR_SECONDS, SLATE_BUILD_LEAD_MIN, STAKE, STAKE_MODE,
                     STATE_FILE, TICKETS_FILE, CASHOUT_MULT, TRAIL_PCT)
from .execution import ADAPTER
from .live import monitor_tick
from .odds import apply_edge_gate, price_candidates
from .sports import enabled_adapters
from .telegram import tg_poll, tg_send
from .utils import load_json, log_row, save_json
from .validate import validate_and_place


def build_slate(tickets, sport):
    games = sport.schedule()
    if not games:
        log_row("SLATE", f"no {sport.key} games today"); return 0
    print(f"Building {sport.name} slate: model, prices, ticket architect...")
    main_cands, game_meta = sport.build_candidates(games)
    totals_cands = sport.build_totals_candidates(game_meta)
    price_candidates(main_cands, totals_cands, game_meta, sport)
    main_cands = apply_edge_gate(main_cands)
    totals_cands = apply_edge_gate(totals_cands)

    window, legs_rng = sport.odds_window, sport.legs_range
    total_placed = 0
    families = (
        ("MAIN", main_cands, MAX_MAIN_TICKETS,
         f"- this family is {', '.join(sorted(sport.main_types))} for {sport.name}"),
        ("TOTALS", totals_cands, MAX_TOTALS_TICKETS,
         "- this family is ONLY scoring totals: game totals, team totals, "
         "first-period lines. NEVER include a moneyline.\n"
         "- the 'why' fields carry the model's projections and, where a book "
         "price exists, the measured edge — trust the bigger edges"),
    )
    for family, cands, cap, rules in families:
        if len(cands) < legs_rng[0]:
            continue
        try:
            props = claude_build(cands, family, cap, window, legs_rng, rules)
            total_placed += validate_and_place(
                props, {c["id"]: c for c in cands}, tickets,
                family, cap, window, legs_rng, sport)
        except Exception as e:
            log_row("SLATE", f"{sport.key} {family} architect error {e}")

    save_json(TICKETS_FILE, tickets)
    return total_placed


# ====================================================================
# KILL SWITCH
# ====================================================================

_tickets_ref = []

def kill(reason="manual"):
    for t in _tickets_ref:
        if t["status"] == "OPEN":
            ADAPTER.cancel(t)
            t["status"], t["value"] = "KILLED", t["stake"]
            bankroll.credit(t["stake"], f'{t["name"]} refund')
    save_json(TICKETS_FILE, _tickets_ref)
    log_row("KILL", reason)
    tg_send(f"🔪 KILL SWITCH — all open tickets cancelled ({reason})")
    print(f"🔪 killed ({reason})")


def _sigint(_sig, _frame):
    kill("Ctrl+C")
    sys.exit(0)


# ====================================================================
# MAIN
# ====================================================================

def _slate_due(sport, state, today):
    """True when this sport's slate should be built now."""
    if state.setdefault("built", {}).get(sport.key) == today:
        return False
    try:
        games = sport.schedule()
    except Exception as e:
        print(f"{sport.key} schedule error: {e}")
        return False
    starts = []
    for g in games:
        raw = g.get("gameDate") or g.get("date") or g.get("startTimeUTC")
        if raw:
            try:
                starts.append(datetime.fromisoformat(raw.replace("Z", "+00:00")))
            except ValueError:
                pass
    if not starts:
        return False
    mins = (min(starts) - datetime.now(timezone.utc)).total_seconds() / 60
    return mins <= SLATE_BUILD_LEAD_MIN


def main():
    global _tickets_ref
    signal.signal(signal.SIGINT, _sigint)
    tickets = load_json(TICKETS_FILE, [])
    state = load_json(STATE_FILE, {"tg_offset": 0, "built": {}, "crunch": {}})
    state.setdefault("built", {})
    state.setdefault("crunch", {})
    _tickets_ref = tickets
    b = bankroll.status()
    sports = enabled_adapters()
    print(f"Parlay Engine v4 — {ADAPTER.name}\n"
          f"Sports: {', '.join(s.name for s in sports)}\n"
          f"Stake ${STAKE:.2f} ({STAKE_MODE}) | bankroll ${b['balance']:.2f} | "
          f"daily loss limit ${b['limit']:.2f}\n"
          f"Rug pull {CASHOUT_MULT}x or -{TRAIL_PCT:.0%} off peak")
    tg_send(f"🎟 Parlay Engine v4 up ({ADAPTER.name}) — "
            f"{', '.join(s.name for s in sports)}")

    while True:
        tg_poll(tickets, state, kill)
        today = datetime.now().strftime("%Y-%m-%d")
        if bankroll.limit_breached():
            log_row("SLATE", "daily loss limit reached — no new tickets")
        else:
            for sport in sports:
                if _slate_due(sport, state, today):
                    try:
                        if build_slate(tickets, sport) == 0:
                            tg_send(f"🎟 {sport.name} slate built but every "
                                    f"ticket stood down.")
                    except Exception as e:
                        print(f"{sport.key} slate error: {e}")
                    state["built"][sport.key] = today
                    save_json(STATE_FILE, state)
        monitor_tick(tickets, state)
        time.sleep(MONITOR_SECONDS)
