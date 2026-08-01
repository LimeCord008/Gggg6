"""Model backtest — grade the totals model's candidates on past slates.

Run: python -m parlay_engine.backtest --days 7 [--sport mlb]

For each past date, rebuilds the TOTALS candidate pool exactly as the live
engine would and grades every candidate against the actual final score. The
Claude architect step is skipped — this measures the model's signals, not
ticket construction.

HONEST CAVEAT: team and pitcher stats are fetched as of TODAY, so past dates
see a little future information. Treat this as a calibration sanity check,
not a rigorous point-in-time backtest.
"""

import argparse
from datetime import datetime, timedelta

from .grader import calibration_buckets
from .sports import get_adapter
from .utils import save_json

BACKTEST_FILE = "parlay_backtest.json"


def usable_finals(sport, games):
    out = []
    for g in games:
        try:
            ctx = sport.game_ctx(g)
        except Exception:
            continue
        if ctx["state"] != "Final":
            continue
        if ctx["home_score"] == 0 and ctx["away_score"] == 0:
            continue          # postponed/abandoned games report no score
        out.append(g)
    return out


def backtest(sport, days):
    graded = []
    for i in range(1, days + 1):
        date = (datetime.now() - timedelta(days=i)).strftime("%Y-%m-%d")
        try:
            games = usable_finals(sport, sport.schedule(date))
        except Exception as e:
            print(f"{date}: schedule fetch failed ({e}) — skipped")
            continue
        if not games:
            print(f"{date}: no completed games")
            continue
        _, game_meta = sport.build_candidates(games)
        by_pk = {sport.game_id(g): g for g in games}
        cands = sport.build_totals_candidates(game_meta)
        settled = 0
        for c in cands:
            game = by_pk.get(c["game_pk"])
            if game is None:
                continue
            leg = {**c, "status": "PENDING"}
            if sport.settle_leg(leg, game, {}):
                graded.append({"date": date, "type": c["type"], "p": c["p"],
                               "pick": c["pick"], "game": c["game"],
                               "status": leg["status"]})
                settled += 1
        print(f"{date}: {len(games)} finals, {len(cands)} candidates, "
              f"{settled} graded")
    return graded


def report(graded, sport):
    print(f"\n=== {sport.name} TOTALS MODEL BACKTEST ===")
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
    return {"sport": sport.key, "by_type": by_type, "calibration": calib,
            "legs": graded}


def main():
    ap = argparse.ArgumentParser(description="Backtest the totals model.")
    ap.add_argument("--days", type=int, default=7,
                    help="How many past days to grade (default 7)")
    ap.add_argument("--sport", default="mlb", help="sport key (default mlb)")
    args = ap.parse_args()
    sport = get_adapter(args.sport)
    graded = backtest(sport, args.days)
    out = report(graded, sport)
    if out:
        save_json(BACKTEST_FILE, out)
        print(f"Backtest written to {BACKTEST_FILE}")


if __name__ == "__main__":
    main()
