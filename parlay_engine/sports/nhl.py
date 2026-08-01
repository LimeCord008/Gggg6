"""NHL adapter — NHL public API, negative-binomial goal model.

Hockey scores are low enough that the same distribution machinery the MLB
model uses transfers directly: NB goals per side, convolved for the game
total. First-period markets come free from the same convolution.
"""

from datetime import datetime

import requests

from ..config import NHL_API, TOTALS_MIN_P
from ..utils import convolve, implied_odds, p_over_pmf, pmf_vector
from . import register
from .base import SportAdapter

LEAGUE_GPG = 3.1                  # goals per team per game
_STATE = {"FUT": "Preview", "PRE": "Preview", "LIVE": "Live", "CRIT": "Live",
          "OFF": "Final", "FINAL": "Final"}


class NhlAdapter(SportAdapter):
    key, name = "nhl", "NHL"
    odds_sport_key = "icehockey_nhl"
    main_types = {"ML"}
    totals_types = {"GTO", "GTU", "TTO", "TTU", "P1O", "P1U"}
    total_unit = "goals"

    regulation_periods = 3
    live_lead_weight = 0.16         # per goal of lead, per period elapsed
    crunch_periods = (3, 3)
    crunch_max_diff = 1

    # ================================================================
    # Data
    # ================================================================

    def schedule(self, date_str=None):
        date_str = date_str or datetime.now().strftime("%Y-%m-%d")
        try:
            r = requests.get(f"{NHL_API}/score/{date_str}", timeout=20)
            r.raise_for_status()
            return r.json().get("games", [])
        except Exception:
            return []

    def _team_rates(self):
        if hasattr(self, "_rates_cache"):
            return self._rates_cache
        rates = {}
        try:
            r = requests.get(f"{NHL_API}/standings/now", timeout=20)
            for t in r.json().get("standings", []):
                abbrev = (t.get("teamAbbrev") or {}).get("default")
                gp = t.get("gamesPlayed") or 0
                gf, ga = t.get("goalFor"), t.get("goalAgainst")
                if abbrev and gp and gf is not None and ga is not None:
                    rates[abbrev] = {"off": gf / gp, "def": ga / gp}
        except Exception:
            pass
        self._rates_cache = rates
        return rates

    @staticmethod
    def _name(team):
        n = team.get("name") or team.get("commonName") or {}
        if isinstance(n, dict):
            n = n.get("default", "")
        place = team.get("placeName") or {}
        if isinstance(place, dict):
            place = place.get("default", "")
        full = f"{place} {n}".strip()
        return full or team.get("abbrev", "")

    def game_ctx(self, game):
        home, away = game.get("homeTeam", {}), game.get("awayTeam", {})
        period = int((game.get("periodDescriptor") or {}).get("number",
                                                              game.get("period", 0)) or 0)
        h1 = a1 = None
        for ls in (game.get("linescore") or {}).get("byPeriod", []):
            if ls.get("periodDescriptor", {}).get("number") == 1 or ls.get("period") == 1:
                h1, a1 = ls.get("home"), ls.get("away")
        p1_done = period >= 2 and h1 is not None and a1 is not None
        return {"state": _STATE.get(game.get("gameState", ""), "Preview"),
                "period": period,
                "home_score": home.get("score", 0) or 0,
                "away_score": away.get("score", 0) or 0,
                "home_name": self._name(home), "away_name": self._name(away),
                "p1_done": p1_done,
                "p1_total": (h1 + a1) if p1_done else None}

    # ================================================================
    # Model
    # ================================================================

    def build_candidates(self, games):
        rates = self._team_rates()
        cands, game_meta = [], {}
        base = {"off": LEAGUE_GPG, "def": LEAGUE_GPG}
        for g in games:
            home, away = g.get("homeTeam", {}), g.get("awayTeam", {})
            hab, aab = home.get("abbrev"), away.get("abbrev")
            if not (hab and aab):
                continue
            gid = self.game_id(g)
            h, a = rates.get(hab, base), rates.get(aab, base)
            mu_h = (h["off"] + a["def"]) / 2 * 1.03      # modest home ice
            mu_a = (a["off"] + h["def"]) / 2 * 0.97
            pmf_h, pmf_a = pmf_vector(mu_h), pmf_vector(mu_a)
            hname, aname = self._name(home), self._name(away)
            game_meta[gid] = {"home": hname, "away": aname,
                              "mu_home": round(mu_h, 2), "mu_away": round(mu_a, 2),
                              "mu_total": round(mu_h + mu_a, 2),
                              "pmf_home": pmf_h, "pmf_away": pmf_a,
                              "pmf_total": convolve(pmf_h, pmf_a)}
            label = f"{aname} @ {hname}"

            from .mlb import _p_side_wins
            p_home = _p_side_wins(pmf_h, pmf_a)
            side, p = ((hname, p_home) if p_home >= 0.5 else (aname, 1 - p_home))
            p = max(0.30, min(0.72, p))
            cands.append({"id": f"ML{gid}", "type": "ML", "game_pk": gid,
                          "pick": f"{side} ML", "game": label,
                          "p": round(p, 3), "odds": implied_odds(p),
                          "odds_src": "model",
                          "why": f"proj {mu_h:.2f}-{mu_a:.2f} goals"})
        return cands, game_meta

    def build_totals_candidates(self, game_meta):
        cands = []
        for gid, m in game_meta.items():
            label = f'{m["away"]} @ {m["home"]}'
            self._emit(cands, gid, label, "GT", m["pmf_total"], m["mu_total"],
                       f'proj total {m["mu_total"]}')
            for side in ("home", "away"):
                self._emit(cands, gid, label, "TT", m[f"pmf_{side}"],
                           m[f"mu_{side}"], f'proj {m[f"mu_{side}"]}',
                           side=side, team=m[side])
            # first period: roughly a third of the game, slightly below average
            mu1 = m["mu_total"] / 3 * 0.95
            pmf1 = pmf_vector(mu1)
            for line in (0.5, 1.5):
                po = p_over_pmf(line, pmf1)
                for type_, p, word in (("P1O", po, "Over"), ("P1U", 1 - po, "Under")):
                    if p < TOTALS_MIN_P:
                        continue
                    cands.append({"id": f"{type_}{gid}{line}", "type": type_,
                                  "game_pk": gid,
                                  "pick": f"{word} {line} goals 1st period",
                                  "game": label, "p": round(p, 3),
                                  "odds": implied_odds(p), "odds_src": "model",
                                  "line": line, "lam": mu1,
                                  "why": f"λ1={mu1:.2f}"})
                    break
        return cands

    def _emit(self, cands, gid, label, kind, pmf, mu, why, side=None, team=None):
        line = round(mu * 2) / 2
        line = line + 0.5 if line == int(line) else line
        po = p_over_pmf(line, pmf)
        suffix = side[0] if side else ""
        for type_, p, word in ((f"{kind}O", po, "Over"),
                               (f"{kind}U", 1 - po, "Under")):
            if p < TOTALS_MIN_P:
                continue
            pick = (f"{team} {word.lower()} {line} goals" if team
                    else f"{word} {line} goals")
            cands.append({"id": f"{type_}{gid}{suffix}", "type": type_,
                          "game_pk": gid, "pick": pick, "game": label,
                          "p": round(p, 3), "odds": implied_odds(p),
                          "odds_src": "model", "line": line, "lam": mu,
                          "why": why, **({"side": side} if side else {})})
            return


ADAPTER = register(NhlAdapter())
