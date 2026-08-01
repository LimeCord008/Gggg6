"""Offline ticket grader — settle finished games and report performance.

Run: python -m parlay_engine.grader [--sport mlb]

Settles any PENDING legs whose games have finished (works even if the live
monitor wasn't running), then reports ROI per family, hit rates per leg type,
model calibration, and — where legs carried a book price — whether the edge
we thought we had actually paid.
"""

import argparse
from datetime import datetime, timedelta

from .config import REPORT_FILE, TICKETS_FILE
from .live import DEFAULT_SPORT, ticket_sport
from .sports import get_adapter
from .utils import load_json, log_row, now_iso, save_json

DONE_STATES = ("DEAD", "WON_FULL", "CASHED", "KILLED")


def _ticket_dates(tickets):
    """Local dates worth fetching: each open ticket's date and the day before
    (ticket timestamps are UTC; schedules key on local dates)."""
    dates = set()
    for t in tickets:
        if t["status"] != "OPEN":
            continue
        d = datetime.fromisoformat(t["ts"]).date()
        dates.add(d.isoformat())
        dates.add((d - timedelta(days=1)).isoformat())
    return sorted(dates)


def settle_tickets(tickets, only_sport=None):
    """Settle pending legs against final scores; returns #legs settled."""
    open_tickets = [t for t in tickets if t["status"] == "OPEN"
                    and (only_sport is None
                         or t.get("sport", DEFAULT_SPORT) == only_sport)]
    if not open_tickets:
        return 0

    wanted = {t.get("sport", DEFAULT_SPORT) for t in open_tickets}
    games = {}
    for key in wanted:
        try:
            sport = get_adapter(key)
        except KeyError:
            continue
        games[key] = {}
        for d in _ticket_dates(open_tickets):
            try:
                for g in sport.schedule(d):
                    games[key][sport.game_id(g)] = g
            except Exception as e:
                log_row("GRADE", f"{key} schedule fetch failed for {d}: {e}")

    settled, boxes = 0, {}
    for t in open_tickets:
        try:
            sport = ticket_sport(t)
        except KeyError:
            continue
        by_pk = games.get(sport.key, {})
        box_cache = boxes.setdefault(sport.key, {})
        for L in t["legs"]:
            if L["status"] == "PENDING" and L["game_pk"] in by_pk:
                if sport.settle_leg(L, by_pk[L["game_pk"]], box_cache):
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
        bl = [L for L in legs if lo <= L["p"] < hi
              or (i == n_buckets - 1 and L["p"] == 1)]
        if not bl:
            continue
        wins = sum(1 for L in bl if L["status"] == "WON")
        buckets.append({"range": f"{lo:.1f}-{hi:.1f}", "n": len(bl),
                        "predicted": round(sum(L["p"] for L in bl) / len(bl), 3),
                        "actual": round(wins / len(bl), 3)})
    return buckets


def edge_buckets(legs):
    """Did the edge we claimed actually pay?

    Only legs that carried a book price have a measured edge; model-priced
    legs have nothing to have been right or wrong about.
    """
    priced = [L for L in legs if L.get("edge") is not None]
    if not priced:
        return []
    bands = [(-1.0, 0.0, "negative"), (0.0, 0.03, "0-3%"),
             (0.03, 0.06, "3-6%"), (0.06, 1.0, "6%+")]
    out = []
    for lo, hi, label in bands:
        bl = [L for L in priced if lo <= L["edge"] < hi]
        if not bl:
            continue
        wins = sum(1 for L in bl if L["status"] == "WON")
        out.append({"band": label, "n": len(bl),
                    "claimed_edge": round(sum(L["edge"] for L in bl) / len(bl), 3),
                    "predicted": round(sum(L["p"] for L in bl) / len(bl), 3),
                    "actual": round(wins / len(bl), 3)})
    return out


def _summarize(ft):
    staked = sum(t["stake"] for t in ft)
    ret = sum(t.get("cashed", t["value"]) for t in ft)
    return {"tickets": len(ft),
            "full_hits": sum(1 for t in ft if t["status"] == "WON_FULL"),
            "rug_pulls": sum(1 for t in ft if t["status"] == "CASHED"),
            "dead": sum(1 for t in ft if t["status"] == "DEAD"),
            "killed": sum(1 for t in ft if t["status"] == "KILLED"),
            "staked": round(staked, 2), "returned": round(ret, 2),
            "pnl": round(ret - staked, 2),
            "roi": round((ret - staked) / staked, 3) if staked else 0.0}


def build_report(tickets, only_sport=None):
    scoped = [t for t in tickets
              if only_sport is None or t.get("sport", DEFAULT_SPORT) == only_sport]
    done = [t for t in scoped if t["status"] in DONE_STATES]

    families = {f: _summarize([t for t in done if t.get("family") == f])
                for f in ("MAIN", "TOTALS", "CRUNCH")
                if any(t.get("family") == f for t in done)}
    sports = {s: _summarize([t for t in done
                             if t.get("sport", DEFAULT_SPORT) == s])
              for s in sorted({t.get("sport", DEFAULT_SPORT) for t in done})}

    settled_legs = [L for t in scoped for L in t["legs"]
                    if L["status"] in ("WON", "LOST")]
    leg_types = {}
    for lt in sorted({L["type"] for L in settled_legs}):
        tl = [L for L in settled_legs if L["type"] == lt]
        wins = sum(1 for L in tl if L["status"] == "WON")
        leg_types[lt] = {"n": len(tl), "wins": wins,
                         "hit_rate": round(wins / len(tl), 3),
                         "predicted_p": round(sum(L["p"] for L in tl) / len(tl), 3)}

    return {"generated": now_iso(), "sport": only_sport or "all",
            "families": families, "sports": sports, "leg_types": leg_types,
            "calibration": calibration_buckets(settled_legs),
            "edge": edge_buckets(settled_legs)}


def print_report(rep):
    print("\n=== PARLAY PERFORMANCE REPORT ===")
    if not rep["families"]:
        print("No finished tickets yet.")
    for fam, s in rep["families"].items():
        print(f'{fam:7s} {s["tickets"]} tickets | hits {s["full_hits"]} | '
              f'rug-pulls {s["rug_pulls"]} | dead {s["dead"]} | '
              f'${s["staked"]:.2f} -> ${s["returned"]:.2f} '
              f'({s["pnl"]:+.2f}, ROI {s["roi"]:+.1%})')
    if len(rep["sports"]) > 1:
        print("\nBy sport")
        for sp, s in rep["sports"].items():
            print(f'  {sp:5s} {s["tickets"]:3d} tickets  {s["pnl"]:+.2f}  '
                  f'ROI {s["roi"]:+.1%}')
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
    if rep["edge"]:
        print("\nDid the edge pay? (book-priced legs only)")
        for b in rep["edge"]:
            print(f'  edge {b["band"]:>8s}: n={b["n"]:4d}  '
                  f'claimed {b["claimed_edge"]:+.3f}  '
                  f'predicted {b["predicted"]:.3f}  actual {b["actual"]:.3f}')


def main():
    ap = argparse.ArgumentParser(description="Grade placed tickets.")
    ap.add_argument("--sport", default=None, help="limit to one sport key")
    args = ap.parse_args()

    tickets = load_json(TICKETS_FILE, [])
    if not tickets:
        print(f"No tickets in {TICKETS_FILE} — nothing to grade.")
        return
    settled = settle_tickets(tickets, args.sport)
    save_json(TICKETS_FILE, tickets)
    print(f"Settled {settled} pending legs.")
    rep = build_report(tickets, args.sport)
    save_json(REPORT_FILE, rep)
    print_report(rep)
    print(f"\nReport written to {REPORT_FILE}")


if __name__ == "__main__":
    main()
