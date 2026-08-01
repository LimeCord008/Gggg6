"""Offline ticket grader — settle finished games and report performance.

Run: python -m parlay_engine.grader
Settles any PENDING legs whose games have gone Final (works even if the
live monitor wasn't running), then reports ROI per family, hit rates per
leg type, and model calibration (predicted p vs actual win rate).
"""

from datetime import datetime, timedelta

from .config import REPORT_FILE, TICKETS_FILE
from .data_mlb import schedule_for
from .live import settle_leg
from .utils import load_json, log_row, now_iso, save_json

DONE_STATES = ("DEAD", "WON_FULL", "CASHED", "KILLED")


def _ticket_dates(tickets):
    """Local dates worth fetching: each open ticket's date and the day before
    (ticket timestamps are UTC; MLB schedules key on local dates)."""
    dates = set()
    for t in tickets:
        if t["status"] != "OPEN":
            continue
        d = datetime.fromisoformat(t["ts"]).date()
        dates.add(d.isoformat())
        dates.add((d - timedelta(days=1)).isoformat())
    return sorted(dates)


def settle_tickets(tickets):
    """Settle pending legs against final scores; returns #legs settled."""
    games_by_pk = {}
    for d in _ticket_dates(tickets):
        try:
            for g in schedule_for(d):
                games_by_pk[g["gamePk"]] = g
        except Exception as e:
            log_row("GRADE", f"schedule fetch failed for {d}: {e}")

    settled, box_cache = 0, {}
    for t in tickets:
        if t["status"] != "OPEN":
            continue
        for L in t["legs"]:
            if L["status"] == "PENDING" and L["game_pk"] in games_by_pk:
                if settle_leg(L, games_by_pk[L["game_pk"]], box_cache):
                    settled += 1
        if any(L["status"] == "LOST" for L in t["legs"]):
            t["status"], t["value"] = "DEAD", 0.0
        elif all(L["status"] == "WON" for L in t["legs"]):
            t["status"], t["value"] = "WON_FULL", t["potential"]
    return settled


def calibration_buckets(legs, n_buckets=5):
    """Bucketed model p vs actual win rate over settled legs."""
    buckets = []
    for i in range(n_buckets):
        lo, hi = i / n_buckets, (i + 1) / n_buckets
        bl = [L for L in legs if lo <= L["p"] < hi or (i == n_buckets - 1 and L["p"] == 1)]
        if not bl:
            continue
        wins = sum(1 for L in bl if L["status"] == "WON")
        buckets.append({"range": f"{lo:.1f}-{hi:.1f}", "n": len(bl),
                        "predicted": round(sum(L["p"] for L in bl) / len(bl), 3),
                        "actual": round(wins / len(bl), 3)})
    return buckets


def build_report(tickets):
    done = [t for t in tickets if t["status"] in DONE_STATES]
    families = {}
    for fam in ("MAIN", "TOTALS", "CRUNCH"):
        ft = [t for t in done if t.get("family") == fam]
        if not ft:
            continue
        staked = sum(t["stake"] for t in ft)
        ret = sum(t.get("cashed", t["value"]) for t in ft)
        families[fam] = {
            "tickets": len(ft),
            "full_hits": sum(1 for t in ft if t["status"] == "WON_FULL"),
            "rug_pulls": sum(1 for t in ft if t["status"] == "CASHED"),
            "dead": sum(1 for t in ft if t["status"] == "DEAD"),
            "killed": sum(1 for t in ft if t["status"] == "KILLED"),
            "staked": round(staked, 2), "returned": round(ret, 2),
            "pnl": round(ret - staked, 2),
            "roi": round((ret - staked) / staked, 3) if staked else 0.0,
        }

    settled_legs = [L for t in tickets for L in t["legs"]
                    if L["status"] in ("WON", "LOST")]
    leg_types = {}
    for lt in sorted({L["type"] for L in settled_legs}):
        tl = [L for L in settled_legs if L["type"] == lt]
        wins = sum(1 for L in tl if L["status"] == "WON")
        leg_types[lt] = {"n": len(tl), "wins": wins,
                         "hit_rate": round(wins / len(tl), 3),
                         "predicted_p": round(sum(L["p"] for L in tl) / len(tl), 3)}

    return {"generated": now_iso(),
            "families": families,
            "leg_types": leg_types,
            "calibration": calibration_buckets(settled_legs)}


def print_report(rep):
    print("\n=== PARLAY PERFORMANCE REPORT ===")
    if not rep["families"]:
        print("No finished tickets yet.")
    for fam, s in rep["families"].items():
        print(f'{fam:7s} {s["tickets"]} tickets | hits {s["full_hits"]} | '
              f'rug-pulls {s["rug_pulls"]} | dead {s["dead"]} | '
              f'${s["staked"]:.2f} -> ${s["returned"]:.2f} '
              f'({s["pnl"]:+.2f}, ROI {s["roi"]:+.1%})')
    if rep["leg_types"]:
        print("\nLeg type   n   wins  hit%   model p")
        for lt, s in rep["leg_types"].items():
            print(f'{lt:8s} {s["n"]:4d} {s["wins"]:5d}  {s["hit_rate"]:.1%}   '
                  f'{s["predicted_p"]:.3f}')
    if rep["calibration"]:
        print("\nCalibration (model p vs actual win rate)")
        for b in rep["calibration"]:
            print(f'  p {b["range"]}: n={b["n"]:4d}  '
                  f'predicted {b["predicted"]:.3f}  actual {b["actual"]:.3f}')


def main():
    tickets = load_json(TICKETS_FILE, [])
    if not tickets:
        print(f"No tickets in {TICKETS_FILE} — nothing to grade.")
        return
    settled = settle_tickets(tickets)
    save_json(TICKETS_FILE, tickets)
    print(f"Settled {settled} pending legs.")
    rep = build_report(tickets)
    save_json(REPORT_FILE, rep)
    print_report(rep)
    print(f"\nReport written to {REPORT_FILE}")


if __name__ == "__main__":
    main()
