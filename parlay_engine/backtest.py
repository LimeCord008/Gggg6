"""Model backtest — grade the totals model's candidates on past slates.

Run: python -m parlay_engine.backtest --days 7

For each past date, rebuilds the TOTALS candidate pool (NRFI/YRFI, game and
team totals, 1st-inning lines) exactly as the live engine would and grades
each candidate against the actual final linescore. The Claude architect step
is skipped — this measures the model's signals, not ticket construction.

HONEST CAVEAT: team and pitcher stats are fetched as of TODAY, so past
dates see a little future information. Treat this as a sanity-check
calibration of the model, not a rigorous point-in-time backtest.
"""

import argparse
from datetime import datetime, timedelta

from .config import PARK_HR
from .data_mlb import pitcher_stats, schedule_for
from .grader import calibration_buckets
from .live import settle_leg
from .utils import save_json

BACKTEST_FILE = "parlay_backtest.json"

_SKIP_STATES = ("Postponed", "Cancelled", "Suspended")


def usable_finals(games):
    out = []
    for g in games:
        if g["status"]["abstractGameState"] != "Final":
            continue
        if any(s in g["status"].get("detailedState", "") for s in _SKIP_STATES):
            continue
        if not (g.get("linescore") or {}).get("innings"):
            continue
        out.append(g)
    return out


def meta_for(game):
    """The game_meta entry build_candidates would have produced pre-game."""
    home, away = game["teams"]["home"], game["teams"]["away"]
    hsp = home.get("probablePitcher") or {}
    asp = away.get("probablePitcher") or {}
    hs, as_ = pitcher_stats(hsp.get("id")), pitcher_stats(asp.get("id"))
    if not (hs and as_):
        return None
    venue = (game.get("venue") or {}).get("name", "")
    return {"home": home["team"]["name"], "away": away["team"]["name"],
            "home_id": home["team"]["id"], "away_id": away["team"]["id"],
            "venue": venue, "pf": PARK_HR.get(venue, 1.0),
            "hs": hs, "as": as_, "hsp": hsp, "asp": asp}


def backtest(days):
    from .model import build_totals_candidates   # late import: pulls ESPN deps
    graded = []
    for i in range(1, days + 1):
        date = (datetime.now() - timedelta(days=i)).strftime("%Y-%m-%d")
        try:
            games = usable_finals(schedule_for(date))
        except Exception as e:
            print(f"{date}: schedule fetch failed ({e}) — skipped")
            continue
        by_pk, game_meta = {}, {}
        for g in games:
            m = meta_for(g)
            if m:
                game_meta[g["gamePk"]] = m
                by_pk[g["gamePk"]] = g
        cands = build_totals_candidates(game_meta)
        settled = 0
        for c in cands:
            leg = {**c, "status": "PENDING"}
            if settle_leg(leg, by_pk[c["game_pk"]], {}):
                graded.append({"date": date, "type": c["type"], "p": c["p"],
                               "pick": c["pick"], "game": c["game"],
                               "status": leg["status"]})
                settled += 1
        print(f"{date}: {len(games)} finals, {len(cands)} candidates, "
              f"{settled} graded")
    return graded


def report(graded):
    print("\n=== TOTALS MODEL BACKTEST ===")
    if not graded:
        print("Nothing graded.")
        return {}
    print("Type     n   wins  hit%   model p")
    by_type = {}
    for lt in sorted({g["type"] for g in graded}):
        gl = [g for g in graded if g["type"] == lt]
        wins = sum(1 for g in gl if g["status"] == "WON")
        by_type[lt] = {"n": len(gl), "wins": wins,
                       "hit_rate": round(wins / len(gl), 3),
                       "predicted_p": round(sum(g["p"] for g in gl) / len(gl), 3)}
        print(f'{lt:6s} {len(gl):4d} {wins:5d}  {wins/len(gl):.1%}   '
              f'{by_type[lt]["predicted_p"]:.3f}')
    calib = calibration_buckets(graded)
    print("\nCalibration (model p vs actual win rate)")
    for b in calib:
        print(f'  p {b["range"]}: n={b["n"]:4d}  '
              f'predicted {b["predicted"]:.3f}  actual {b["actual"]:.3f}')
    print("\nCaveat: stats are as-of-today (slight lookahead) — "
          "sanity check, not a point-in-time backtest.")
    return {"by_type": by_type, "calibration": calib, "legs": graded}


def main():
    ap = argparse.ArgumentParser(description="Backtest the totals model.")
    ap.add_argument("--days", type=int, default=7,
                    help="How many past days to grade (default 7)")
    args = ap.parse_args()
    graded = backtest(args.days)
    out = report(graded)
    if out:
        save_json(BACKTEST_FILE, out)
        print(f"Backtest written to {BACKTEST_FILE}")


if __name__ == "__main__":
    main()
