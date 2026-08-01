"""Deep-analysis run model and candidate builders for the MAIN and TOTALS pools.

Odds on candidates are model-implied placeholders (odds_src="model") until
odds.price_candidates overlays live book prices where available.
"""

import math

from .config import (LEAGUE_RPG, PARK_HR, PARK_RUNS, TOTALS_MIN_P,
                     VIG_PROPS)
from .data_espn import espn_headlines, espn_injury_names
from .data_mlb import (batter_last7, hr_leaders, pitcher_stats,
                       recent_transaction_flags, team_run_rates)
from .utils import implied_odds, log_row, p_over


def game_run_model(meta):
    """Expected runs per side via blended rates, starter, and park.
    Honest note: starter quality partially overlaps team RA — this is a
    calibrated heuristic, not a market-beating projection by itself."""
    pr = PARK_RUNS.get(meta["venue"], 1.0)
    ho = team_run_rates(meta["home_id"])
    ao = team_run_rates(meta["away_id"])
    h_off = 0.6 * ho["off"] + 0.4 * ho["recent_off"]
    a_off = 0.6 * ao["off"] + 0.4 * ao["recent_off"]

    def starter_adj(opp_sp):
        era = (opp_sp or {}).get("era", LEAGUE_RPG)
        return max(0.75, min(1.30, (era / 4.3) ** 0.6))

    lam_home = h_off * (ao["def"] / LEAGUE_RPG) ** 0.5 * starter_adj(meta["as"]) * pr
    lam_away = a_off * (ho["def"] / LEAGUE_RPG) ** 0.5 * starter_adj(meta["hs"]) * pr
    lam_total = lam_home + lam_away
    lam_first = lam_total / 9 * 1.15   # 1st inning scores above-average (top of order)
    return {"lam_home": round(lam_home, 2), "lam_away": round(lam_away, 2),
            "lam_total": round(lam_total, 2), "lam_first": round(lam_first, 2),
            "park_runs": pr,
            "form": f'off R/G blend H {h_off:.1f} / A {a_off:.1f}'}


def build_candidates(games):
    """MAIN family pool (ML / K / HR) + per-game metadata."""
    txn = recent_transaction_flags()
    injured = espn_injury_names()
    heads = " | ".join(espn_headlines()).lower()
    cands, excluded, game_meta = [], [], {}

    def blocked(pid, name):
        if pid in txn:
            return f"roster move: {txn[pid]}"
        n = (name or "").lower()
        if n and n in injured:
            return "ESPN injury report"
        last = n.split()[-1] if n else ""
        if last and len(last) > 3 and last in heads:
            return "in breaking headlines"
        return ""

    for g in games:
        pk = g["gamePk"]
        home, away = g["teams"]["home"], g["teams"]["away"]
        venue = (g.get("venue") or {}).get("name", "")
        hsp = home.get("probablePitcher") or {}
        asp = away.get("probablePitcher") or {}
        hs, as_ = pitcher_stats(hsp.get("id")), pitcher_stats(asp.get("id"))
        game_meta[pk] = {"home": home["team"]["name"], "away": away["team"]["name"],
                         "home_id": home["team"]["id"], "away_id": away["team"]["id"],
                         "venue": venue, "pf": PARK_HR.get(venue, 1.0),
                         "hs": hs, "as": as_, "hsp": hsp, "asp": asp}
        label = f'{away["team"]["name"]} @ {home["team"]["name"]}'

        for sp, tag in ((hsp, "home"), (asp, "away")):
            why = blocked(sp.get("id"), sp.get("fullName"))
            if why:
                excluded.append(f'{sp.get("fullName")} — {why}')
                game_meta[pk][f"{tag}_blocked"] = True

        if hs and as_ and not game_meta[pk].get("home_blocked") \
           and not game_meta[pk].get("away_blocked"):
            h_score = (4.5 - hs["era"]) + (1.30 - hs["whip"]) * 2 + 0.25
            a_score = (4.5 - as_["era"]) + (1.30 - as_["whip"]) * 2
            p = max(0.42, min(0.62, 0.5 + (h_score - a_score) * 0.04))
            side = game_meta[pk]["home"] if p >= 0.5 else game_meta[pk]["away"]
            p = p if p >= 0.5 else 1 - p
            cands.append({"id": f"ML{pk}", "type": "ML", "game_pk": pk,
                          "pick": f"{side} ML", "game": label,
                          "p": round(p, 3), "odds": implied_odds(p),
                          "odds_src": "model",
                          "why": f"starter edge ({side})"})

        for sp, st in ((hsp, hs), (asp, as_)):
            if st and st.get("k9", 0) >= 9.5 and st.get("k_per_start", 0) >= 6 \
               and not blocked(sp.get("id"), sp.get("fullName")):
                line = max(4.5, round(st["k_per_start"] - 1.5) - 0.5)
                cands.append({"id": f"K{sp.get('id')}", "type": "K", "game_pk": pk,
                              "pick": f'{sp.get("fullName")} over {line} Ks',
                              "game": label, "p": 0.62,
                              "odds": implied_odds(0.62, VIG_PROPS),
                              "odds_src": "model",
                              "why": f'K/9 {st["k9"]}, avg {st["k_per_start"]:.1f}/start',
                              "player_id": sp.get("id"), "line": line})

    today_teams = {}
    for pk, m in game_meta.items():
        today_teams[m["home"].lower()] = (pk, m["as"], m["pf"])
        today_teams[m["away"].lower()] = (pk, m["hs"], m["pf"])
    for ld in hr_leaders():
        team = (ld.get("team") or {}).get("name", "").lower()
        if team not in today_teams:
            continue
        pk, opp_sp, pf = today_teams[team]
        person = ld.get("person") or {}
        pid, name = person.get("id"), person.get("fullName", "?")
        why_block = blocked(pid, name)
        if why_block:
            excluded.append(f"{name} — {why_block}")
            continue
        form = batter_last7(pid)
        if form["tag"] == "COLD":
            excluded.append(f"{name} — cold last 7 ({form['avg7']})")
            continue
        base = 0.13 + (0.03 if form["tag"] == "HOT" else 0)
        if opp_sp and opp_sp.get("hr9", 0) >= 1.3:
            base += 0.04
        p = max(0.07, min(0.26, base * pf))
        m = game_meta[pk]
        cands.append({"id": f"HR{pid}", "type": "HR", "game_pk": pk,
                      "pick": f"{name} to hit a HR",
                      "game": f'{m["away"]} @ {m["home"]}',
                      "p": round(p, 3), "odds": implied_odds(p, VIG_PROPS),
                      "odds_src": "model",
                      "why": f'{form["tag"]} l7, opp HR/9 '
                             f'{opp_sp.get("hr9","?")}, park {pf}',
                      "player_id": pid})

    for e in excluded[:15]:
        log_row("EXCLUDED", e)
    return cands, game_meta


def build_totals_candidates(game_meta):
    """TOTALS family pool — NEVER contains a moneyline. Deep model first."""
    cands = []
    for pk, m in game_meta.items():
        if not (m["hs"] and m["as"]):
            continue
        mod = game_run_model(m)
        m["model"] = mod
        label = f'{m["away"]} @ {m["home"]}'
        lam, lam1 = mod["lam_total"], mod["lam_first"]
        why_base = (f'λ={lam} ({mod["form"]}, park {mod["park_runs"]})')

        # --- Game total: pick the model's stronger side of the nearest .5 ---
        line = round(lam * 2) / 2
        line = line + 0.5 if line == int(line) else line
        po = p_over(line, lam)
        if po >= TOTALS_MIN_P:
            cands.append({"id": f"GTO{pk}", "type": "GTO", "game_pk": pk,
                          "pick": f"Over {line} runs", "game": label,
                          "p": round(po, 3), "odds": implied_odds(po),
                          "odds_src": "model",
                          "line": line, "lam": lam, "why": why_base})
        elif (1 - po) >= TOTALS_MIN_P:
            cands.append({"id": f"GTU{pk}", "type": "GTU", "game_pk": pk,
                          "pick": f"Under {line} runs", "game": label,
                          "p": round(1 - po, 3), "odds": implied_odds(1 - po),
                          "odds_src": "model",
                          "line": line, "lam": lam, "why": why_base})

        # --- Team totals ---
        for side, lam_s in (("home", mod["lam_home"]), ("away", mod["lam_away"])):
            tname = m[side]
            tl = round(lam_s * 2) / 2
            tl = tl + 0.5 if tl == int(tl) else tl
            pto = p_over(tl, lam_s)
            if pto >= TOTALS_MIN_P:
                cands.append({"id": f"TTO{pk}{side[0]}", "type": "TTO",
                              "game_pk": pk, "pick": f"{tname} over {tl} runs",
                              "game": label, "p": round(pto, 3),
                              "odds": implied_odds(pto), "odds_src": "model",
                              "line": tl, "lam": lam_s,
                              "side": side, "why": f"λ_{side}={lam_s}"})
            elif (1 - pto) >= TOTALS_MIN_P:
                cands.append({"id": f"TTU{pk}{side[0]}", "type": "TTU",
                              "game_pk": pk, "pick": f"{tname} under {tl} runs",
                              "game": label, "p": round(1 - pto, 3),
                              "odds": implied_odds(1 - pto), "odds_src": "model",
                              "line": tl, "lam": lam_s,
                              "side": side, "why": f"λ_{side}={lam_s}"})

        # --- First-inning scores ---
        p_nrfi = math.exp(-lam1)                      # P(0 runs in 1st)
        p_f1_o15 = 1 - math.exp(-lam1) * (1 + lam1)   # P(>=2 runs in 1st)
        p_f1_u15 = 1 - p_f1_o15
        if p_nrfi >= 0.58:
            cands.append({"id": f"NR{pk}", "type": "NRFI", "game_pk": pk,
                          "pick": "No run 1st inning", "game": label,
                          "p": round(p_nrfi, 3), "odds": implied_odds(p_nrfi),
                          "odds_src": "model",
                          "lam": lam1, "why": f"λ1={lam1}, both starters sharp"})
        if (1 - p_nrfi) >= 0.60:
            cands.append({"id": f"YR{pk}", "type": "YRFI", "game_pk": pk,
                          "pick": "Run scores 1st inning", "game": label,
                          "p": round(1 - p_nrfi, 3), "odds": implied_odds(1 - p_nrfi),
                          "odds_src": "model",
                          "lam": lam1, "why": f"λ1={lam1}, leaky environment"})
        if p_f1_o15 >= 0.20:   # longshot spice leg, big odds, hot parks only
            cands.append({"id": f"F1O{pk}", "type": "F1O", "game_pk": pk,
                          "pick": "Over 1.5 runs 1st inning", "game": label,
                          "p": round(p_f1_o15, 3),
                          "odds": implied_odds(p_f1_o15, VIG_PROPS),
                          "odds_src": "model",
                          "line": 1.5, "lam": lam1, "why": f"λ1={lam1} (hot env)"})
        if p_f1_u15 >= 0.85:   # cheap glue leg to fill tickets
            cands.append({"id": f"F1U{pk}", "type": "F1U", "game_pk": pk,
                          "pick": "Under 1.5 runs 1st inning", "game": label,
                          "p": round(p_f1_u15, 3), "odds": implied_odds(p_f1_u15),
                          "odds_src": "model",
                          "line": 1.5, "lam": lam1, "why": f"λ1={lam1}"})
    return cands
