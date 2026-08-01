"""Slate build, kill switch, and the main monitor loop."""

import signal
import sys
import time
from datetime import datetime, timezone

from .architect import claude_build
from .config import (CRUNCH_INNINGS, CRUNCH_MAX_PER_DAY, CRUNCH_ODDS,
                     LEGS_MAX, LEGS_MIN, MAX_MAIN_TICKETS,
                     MAX_TOTALS_TICKETS, MONITOR_SECONDS, ODDS_WINDOW,
                     SLATE_BUILD_LEAD_MIN, STAKE, STATE_FILE, TICKETS_FILE,
                     CASHOUT_MULT, TRAIL_PCT)
from .data_mlb import schedule_today
from .execution import ADAPTER
from .live import monitor_tick
from .model import build_candidates, build_totals_candidates
from .odds import price_candidates
from .telegram import tg_poll, tg_send
from .utils import load_json, log_row, save_json
from .validate import validate_and_place


def build_slate(tickets):
    games = schedule_today()
    if not games:
        log_row("SLATE", "no games today"); return
    print("Building slate: pitchers, form, parks, run model, txns, ESPN...")
    main_cands, game_meta = build_candidates(games)
    totals_cands = build_totals_candidates(game_meta)
    price_candidates(main_cands, totals_cands, game_meta)

    total_placed = 0
    if len(main_cands) >= LEGS_MIN:
        try:
            props = claude_build(main_cands, "MAIN", MAX_MAIN_TICKETS,
                                 ODDS_WINDOW, (LEGS_MIN, LEGS_MAX),
                                 "- this family is ML + K props + HR props")
            total_placed += validate_and_place(
                props, {c["id"]: c for c in main_cands}, tickets,
                "MAIN", MAX_MAIN_TICKETS, ODDS_WINDOW, (LEGS_MIN, LEGS_MAX))
        except Exception as e:
            log_row("SLATE", f"MAIN claude error {e}")
    if len(totals_cands) >= LEGS_MIN:
        try:
            props = claude_build(
                totals_cands, "TOTALS", MAX_TOTALS_TICKETS,
                ODDS_WINDOW, (LEGS_MIN, LEGS_MAX),
                "- this family is ONLY run totals: game totals, team totals, "
                "1st-inning lines. NEVER include a moneyline.\n"
                "- the 'why' fields carry Poisson λ from the deep run model — "
                "trust the bigger |p - 0.5| signals")
            total_placed += validate_and_place(
                props, {c["id"]: c for c in totals_cands}, tickets,
                "TOTALS", MAX_TOTALS_TICKETS, ODDS_WINDOW, (LEGS_MIN, LEGS_MAX))
        except Exception as e:
            log_row("SLATE", f"TOTALS claude error {e}")

    save_json(TICKETS_FILE, tickets)
    if total_placed == 0:
        tg_send("🎟 Slate built but every ticket stood down.")


# ====================================================================
# KILL SWITCH
# ====================================================================

_tickets_ref = []

def kill(reason="manual"):
    for t in _tickets_ref:
        if t["status"] == "OPEN":
            ADAPTER.cancel(t)
            t["status"], t["value"] = "KILLED", t["stake"]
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

def main():
    global _tickets_ref
    signal.signal(signal.SIGINT, _sigint)
    tickets = load_json(TICKETS_FILE, [])
    state = load_json(STATE_FILE, {"tg_offset": 0, "built_date": "",
                                   "crunch_date": "", "crunch_count": 0})
    _tickets_ref = tickets
    print(f"Parlay Engine v3 — {ADAPTER.name}\n"
          f"MAIN ≤{MAX_MAIN_TICKETS} ({ODDS_WINDOW[0]}-{ODDS_WINDOW[1]}x) | "
          f"TOTALS ≤{MAX_TOTALS_TICKETS} (no ML, ever) | "
          f"CRUNCH ≤{CRUNCH_MAX_PER_DAY}/day innings {CRUNCH_INNINGS} "
          f"({CRUNCH_ODDS[0]}-{CRUNCH_ODDS[1]}x)\n"
          f"Stake ${STAKE:.2f} | rug pull {CASHOUT_MULT}x or -{TRAIL_PCT:.0%} off peak")
    tg_send(f"🎟 Parlay Engine v3 up ({ADAPTER.name})")

    while True:
        tg_poll(tickets, state, kill)
        today = datetime.now().strftime("%Y-%m-%d")
        if state.get("built_date") != today:
            try:
                games = schedule_today()
                starts = [datetime.fromisoformat(g["gameDate"].replace("Z", "+00:00"))
                          for g in games if g.get("gameDate")]
                if starts:
                    mins = (min(starts) - datetime.now(timezone.utc)
                            ).total_seconds() / 60
                    if mins <= SLATE_BUILD_LEAD_MIN:
                        build_slate(tickets)
                        state["built_date"] = today
                        save_json(STATE_FILE, state)
            except Exception as e:
                print(f"slate error: {e}")
        monitor_tick(tickets, state)
        time.sleep(MONITOR_SECONDS)
