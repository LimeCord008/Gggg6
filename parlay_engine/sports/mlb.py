"""MLB adapter — negative-binomial run model, props, and settlement.

MODEL NOTES
-----------
Team runs are modeled as a negative binomial rather than a Poisson because
run scoring is over-dispersed (variance ~2x mean). Game totals come from
convolving the two team pmfs, so the tails are right by construction instead
of by assumption.

Expected runs for a side blend:
  - that team's offense (season R/G blended with last 7 games)
  - the opposing pitching it actually faces: the starter for as deep as he
    typically goes, the bullpen for the rest
  - the park's run factor
  - how much of the team's best offense is in the posted lineup

Moneylines are derived from the same distributions (P(home outscores away))
rather than a separate ERA heuristic, so the ML and totals views of a game
can never disagree.

Honest limits: starter quality and team run-prevention partially overlap, so
the team-defense term is deliberately weak (exponent 0.3). This is a
calibrated heuristic, not a market-beating projection on its own.
"""

from ..config import (LEAGUE_RPG, PARK_HR, PARK_RUNS, TOTALS_MIN_P, VIG_PROPS)
from ..data_espn import espn_headlines, espn_injury_names
from ..data_mlb import (batter_last7, boxscore, bullpen_era, hr_leaders,
                        lineup_strength, pitcher_stats,
                        recent_transaction_flags, schedule_for, schedule_today,
                        team_run_rates)
from ..utils import (convolve, implied_odds, log_row, p_over_pmf, pmf_vector)
from . import register
from .base import SportAdapter

FIRST_INNING_BOOST = 1.15        # top of the order scores above an average inning


def _era_factor(era):
    return max(0.75, min(1.30, (era / 4.3) ** 0.6))


def _half_line(mu):
    """Nearest half-run line to a mean, never a whole number (no pushes)."""
    line = round(mu * 2) / 2
    return line + 0.5 if line == int(line) else line


def game_run_model(meta, game=None):
    """Expected runs per side, plus the pmfs every market is priced from."""
    pr = PARK_RUNS.get(meta["venue"], 1.0)
    ho, ao = team_run_rates(meta["home_id"]), team_run_rates(meta["away_id"])
    h_off = 0.6 * ho["off"] + 0.4 * ho["recent_off"]
    a_off = 0.6 * ao["off"] + 0.4 * ao["recent_off"]

    h_lineup = (lineup_strength(game, "home", meta["home_id"])
                if game is not None else 1.0)
    a_lineup = (lineup_strength(game, "away", meta["away_id"])
                if game is not None else 1.0)

    def opposing_pitching(starter, opp_team_id):
        """Starter for his usual depth, bullpen for the innings after that."""
        sp_ip = max(3.0, min(7.0, (starter or {}).get("ip_per_start", 5.2)))
        sp_share = sp_ip / 9.0
        sp_f = _era_factor((starter or {}).get("era", LEAGUE_RPG))
        bp_f = _era_factor(bullpen_era(opp_team_id))
        return sp_share * sp_f + (1 - sp_share) * bp_f

    # team run-prevention is a weak residual here: the starter/bullpen blend
    # already carries most of it, so a 0.5 exponent would double-count.
    lam_home = (h_off * (ao["def"] / LEAGUE_RPG) ** 0.3
                * opposing_pitching(meta["as"], meta["away_id"]) * pr * h_lineup)
    lam_away = (a_off * (ho["def"] / LEAGUE_RPG) ** 0.3
                * opposing_pitching(meta["hs"], meta["home_id"]) * pr * a_lineup)

    pmf_home, pmf_away = pmf_vector(lam_home), pmf_vector(lam_away)
    pmf_total = convolve(pmf_home, pmf_away)

    lam_h1 = lam_home / 9 * FIRST_INNING_BOOST
    lam_a1 = lam_away / 9 * FIRST_INNING_BOOST
    pmf_first = convolve(pmf_vector(lam_h1), pmf_vector(lam_a1))

    p_home_win = _p_side_wins(pmf_home, pmf_away)

    return {"lam_home": round(lam_home, 2), "lam_away": round(lam_away, 2),
            "lam_total": round(lam_home + lam_away, 2),
            "lam_first": round(lam_h1 + lam_a1, 2),
            "pmf_home": pmf_home, "pmf_away": pmf_away,
            "pmf_total": pmf_total, "pmf_first": pmf_first,
            "p_home_win": p_home_win,
            "park_runs": pr, "lineup": (round(h_lineup, 2), round(a_lineup, 2)),
            "form": f'off R/G blend H {h_off:.1f} / A {a_off:.1f}'}


def _p_side_wins(pmf_a, pmf_b):
    """P(A outscores B), splitting the tie mass (extra innings are a coin flip)."""
    win = tie = 0.0
    for i, pa in enumerate(pmf_a):
        if pa == 0.0:
            continue
        for j, pb in enumerate(pmf_b):
            if i > j:
                win += pa * pb
            elif i == j:
                tie += pa * pb
    return win + tie / 2


class MlbAdapter(SportAdapter):
    key, name = "mlb", "MLB"
    odds_sport_key = "baseball_mlb"
    main_types = {"ML", "K", "HR"}
    totals_types = {"NRFI", "YRFI", "F1O", "F1U", "GTO", "GTU", "TTO", "TTU"}
    total_unit = "runs"
    regulation_periods = 9
    live_lead_weight = 0.08
    crunch_periods = (5, 9)
    crunch_max_diff = 1

    # ================================================================
    # Data
    # ================================================================

    def schedule(self, date_str=None):
        return schedule_for(date_str) if date_str else schedule_today()

    def boxscore(self, game_pk):
        return boxscore(game_pk)

    def game_ctx(self, game):
        ls = game.get("linescore", {}) or {}
        inning = ls.get("currentInning", 0)
        innings = ls.get("innings", [])
        fi = innings[0] if innings else {}
        p1_done = fi.get("home", {}).get("runs") is not None and inning >= 2
        p1_total = (((fi.get("home", {}) or {}).get("runs", 0) or 0)
                    + ((fi.get("away", {}) or {}).get("runs", 0) or 0)
                    ) if p1_done else None
        teams = ls.get("teams", {})
        return {"state": game["status"]["abstractGameState"],
                "period": inning,
                "home_score": (teams.get("home", {}) or {}).get("runs", 0),
                "away_score": (teams.get("away", {}) or {}).get("runs", 0),
                "home_name": game["teams"]["home"]["team"]["name"],
                "away_name": game["teams"]["away"]["team"]["name"],
                "p1_done": p1_done, "p1_total": p1_total}

    # ================================================================
    # Candidates
    # ================================================================

    def build_candidates(self, games):
        """MAIN pool (ML / K / HR) plus per-game metadata carrying the model."""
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
            m = {"home": home["team"]["name"], "away": away["team"]["name"],
                 "home_id": home["team"]["id"], "away_id": away["team"]["id"],
                 "venue": venue, "pf": PARK_HR.get(venue, 1.0),
                 "hs": hs, "as": as_, "hsp": hsp, "asp": asp}
            game_meta[pk] = m
            label = f'{m["away"]} @ {m["home"]}'

            for sp, tag in ((hsp, "home"), (asp, "away")):
                why = blocked(sp.get("id"), sp.get("fullName"))
                if why:
                    excluded.append(f'{sp.get("fullName")} — {why}')
                    m[f"{tag}_blocked"] = True

            if not (hs and as_):
                continue
            m["model"] = mod = game_run_model(m, g)

            if not m.get("home_blocked") and not m.get("away_blocked"):
                p_home = mod["p_home_win"]
                side, p = ((m["home"], p_home) if p_home >= 0.5
                           else (m["away"], 1 - p_home))
                p = max(0.30, min(0.70, p))     # our model isn't sharp enough to go wider
                cands.append({"id": f"ML{pk}", "type": "ML", "game_pk": pk,
                              "pick": f"{side} ML", "game": label,
                              "p": round(p, 3), "odds": implied_odds(p),
                              "odds_src": "model",
                              "why": f'model win prob {p:.3f} '
                                     f'(λ {mod["lam_home"]}-{mod["lam_away"]})'})

            for sp, st in ((hsp, hs), (asp, as_)):
                if st.get("k9", 0) >= 9.5 and st.get("k_per_start", 0) >= 6 \
                   and not blocked(sp.get("id"), sp.get("fullName")):
                    line = max(4.5, round(st["k_per_start"] - 1.5) - 0.5)
                    cands.append({"id": f"K{sp.get('id')}", "type": "K",
                                  "game_pk": pk,
                                  "pick": f'{sp.get("fullName")} over {line} Ks',
                                  "game": label, "p": 0.62,
                                  "odds": implied_odds(0.62, VIG_PROPS),
                                  "odds_src": "model",
                                  "why": f'K/9 {st["k9"]}, '
                                         f'avg {st["k_per_start"]:.1f}/start',
                                  "player_id": sp.get("id"), "line": line})

        cands += self._hr_candidates(game_meta, blocked, excluded)
        for e in excluded[:15]:
            log_row("EXCLUDED", e)
        return cands, game_meta

    def _hr_candidates(self, game_meta, blocked, excluded):
        out = []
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
            pid, nm = person.get("id"), person.get("fullName", "?")
            why_block = blocked(pid, nm)
            if why_block:
                excluded.append(f"{nm} — {why_block}")
                continue
            form = batter_last7(pid)
            if form["tag"] == "COLD":
                excluded.append(f"{nm} — cold last 7 ({form['avg7']})")
                continue
            base = 0.13 + (0.03 if form["tag"] == "HOT" else 0)
            if opp_sp and opp_sp.get("hr9", 0) >= 1.3:
                base += 0.04
            p = max(0.07, min(0.26, base * pf))
            m = game_meta[pk]
            out.append({"id": f"HR{pid}", "type": "HR", "game_pk": pk,
                        "pick": f"{nm} to hit a HR",
                        "game": f'{m["away"]} @ {m["home"]}',
                        "p": round(p, 3), "odds": implied_odds(p, VIG_PROPS),
                        "odds_src": "model",
                        "why": f'{form["tag"]} l7, opp HR/9 '
                               f'{opp_sp.get("hr9","?")}, park {pf}',
                        "player_id": pid})
        return out

    def build_totals_candidates(self, game_meta):
        """TOTALS pool — never contains a moneyline. Priced off the pmfs."""
        cands = []
        for pk, m in game_meta.items():
            mod = m.get("model")
            if not mod:
                continue
            label = f'{m["away"]} @ {m["home"]}'
            why_base = (f'λ={mod["lam_total"]} ({mod["form"]}, '
                        f'park {mod["park_runs"]})')

            self._emit_total(cands, pk, label, "GT", mod["pmf_total"],
                             mod["lam_total"], why_base)
            for side in ("home", "away"):
                self._emit_total(cands, pk, label, "TT", mod[f"pmf_{side}"],
                                 mod[f"lam_{side}"],
                                 f'λ_{side}={mod[f"lam_{side}"]}',
                                 side=side, team=m[side])

            self._emit_first_inning(cands, pk, label, mod)
        return cands

    def _emit_total(self, cands, pk, label, kind, pmf, mu, why,
                    side=None, team=None):
        line = _half_line(mu)
        po = p_over_pmf(line, pmf)
        suffix = side[0] if side else ""
        for type_, p, word in ((f"{kind}O", po, "Over"),
                               (f"{kind}U", 1 - po, "Under")):
            if p < TOTALS_MIN_P:
                continue
            pick = (f"{team} {word.lower()} {line} runs" if team
                    else f"{word} {line} runs")
            cands.append({"id": f"{type_}{pk}{suffix}", "type": type_,
                          "game_pk": pk, "pick": pick,
                          "game": label, "p": round(p, 3),
                          "odds": implied_odds(p), "odds_src": "model",
                          "line": line, "lam": mu, "why": why,
                          **({"side": side} if side else {})})
            return          # only the stronger side of a line is ever a candidate

    def _emit_first_inning(self, cands, pk, label, mod):
        pmf1, lam1 = mod["pmf_first"], mod["lam_first"]
        p_nrfi = pmf1[0]
        p_o15 = p_over_pmf(1.5, pmf1)
        p_u15 = 1 - p_o15
        if p_nrfi >= 0.58:
            cands.append({"id": f"NR{pk}", "type": "NRFI", "game_pk": pk,
                          "pick": "No run 1st inning", "game": label,
                          "p": round(p_nrfi, 3), "odds": implied_odds(p_nrfi),
                          "odds_src": "model", "lam": lam1,
                          "why": f"λ1={lam1}, both starters sharp"})
        if (1 - p_nrfi) >= 0.60:
            cands.append({"id": f"YR{pk}", "type": "YRFI", "game_pk": pk,
                          "pick": "Run scores 1st inning", "game": label,
                          "p": round(1 - p_nrfi, 3),
                          "odds": implied_odds(1 - p_nrfi),
                          "odds_src": "model", "lam": lam1,
                          "why": f"λ1={lam1}, leaky environment"})
        if p_o15 >= 0.20:      # longshot spice leg, big odds, hot parks only
            cands.append({"id": f"F1O{pk}", "type": "F1O", "game_pk": pk,
                          "pick": "Over 1.5 runs 1st inning", "game": label,
                          "p": round(p_o15, 3),
                          "odds": implied_odds(p_o15, VIG_PROPS),
                          "odds_src": "model", "line": 1.5, "lam": lam1,
                          "why": f"λ1={lam1} (hot env)"})
        if p_u15 >= 0.85:      # cheap glue leg to fill tickets
            cands.append({"id": f"F1U{pk}", "type": "F1U", "game_pk": pk,
                          "pick": "Under 1.5 runs 1st inning", "game": label,
                          "p": round(p_u15, 3), "odds": implied_odds(p_u15),
                          "odds_src": "model", "line": 1.5, "lam": lam1,
                          "why": f"λ1={lam1}"})

    # ================================================================
    # Props
    # ================================================================

    def _player_stat(self, leg, game_pk, box_cache):
        if game_pk not in box_cache:
            try:
                box_cache[game_pk] = self.boxscore(game_pk)
            except Exception:
                return None
        stat = None
        for side in ("home", "away"):
            pdata = box_cache[game_pk]["teams"][side]["players"].get(
                f'ID{leg.get("player_id")}')
            if pdata:
                stat = pdata.get("stats", {})
        return stat

    def settle_prop_leg(self, leg, game, ctx, box_cache):
        if ctx["state"] not in ("Live", "Final"):
            return False
        stat = self._player_stat(leg, self.game_id(game), box_cache)
        if stat is None:
            return False
        final = ctx["state"] == "Final"
        if leg["type"] == "HR":
            if int((stat.get("batting", {}) or {}).get("homeRuns", 0) or 0) > 0:
                leg["status"] = "WON"
            elif final:
                leg["status"] = "LOST"
        elif leg["type"] == "K":
            ks = int((stat.get("pitching", {}) or {}).get("strikeOuts", 0) or 0)
            if ks > leg["line"]:
                leg["status"] = "WON"
            elif final:
                leg["status"] = "LOST"
        return leg["status"] in ("WON", "LOST")

    def prop_live_prob(self, leg, game, ctx, box_cache):
        stat = self._player_stat(leg, self.game_id(game), box_cache)
        if stat is None:
            return None
        inning = ctx["period"]
        if leg["type"] == "HR":
            return max(0.01, leg["p"] * max(0.0, (9 - inning) / 9))
        ks = int((stat.get("pitching", {}) or {}).get("strikeOuts", 0) or 0)
        return max(0.02, min(0.95, leg["p"] + 0.06 * (ks - inning * 0.7)))


ADAPTER = register(MlbAdapter())
