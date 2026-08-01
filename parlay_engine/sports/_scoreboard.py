"""Shared plumbing for ESPN-scoreboard sports (NFL, NBA).

ESPN exposes one scoreboard shape across leagues, so normalization and the
normal-distribution scoring model are written once here and parameterized by
each league's scoring scale.

MODEL: football and basketball scores are high enough that a normal is the
standard approximation, so expected points come from a plain offense/defense
average and the markets are priced off Normal tails. Known limitation: this
ignores football's key-number lumpiness (3 and 7), which distorts spreads far
more than totals — which is why only totals and moneylines are offered.
"""

import requests

from ..config import ESPN_BASE, TOTALS_MIN_P
from ..utils import implied_odds, p_over_normal
from .base import SportAdapter

_STATE = {"pre": "Preview", "in": "Live", "post": "Final"}


def scoreboard(path, date_str):
    """path like 'football/nfl'. date_str is YYYY-MM-DD."""
    r = requests.get(f"{ESPN_BASE}/{path}/scoreboard",
                     params={"dates": date_str.replace("-", "")}, timeout=20)
    r.raise_for_status()
    return r.json().get("events", [])


def _walk_entries(node, out):
    if isinstance(node, dict):
        if "team" in node and "stats" in node:
            out.append(node)
        for v in node.values():
            _walk_entries(v, out)
    elif isinstance(node, list):
        for v in node:
            _walk_entries(v, out)


def standings_rates(path, default_ppg):
    """{team id: {"off": points/game, "def": points allowed/game}} from standings.

    Falls back to the league average for any team the feed doesn't cover, so a
    partial response degrades a single game rather than the whole slate.
    """
    rates = {}
    try:
        league = path.split("/")[-1]
        sport = path.split("/")[0]
        r = requests.get(
            f"https://site.api.espn.com/apis/v2/sports/{sport}/{league}/standings",
            timeout=20)
        entries = []
        _walk_entries(r.json(), entries)
        for e in entries:
            tid = str((e.get("team") or {}).get("id", ""))
            stats = {s.get("name"): s.get("value") for s in e.get("stats", [])}
            gp = stats.get("gamesPlayed") or 0
            pf, pa = stats.get("pointsFor"), stats.get("pointsAgainst")
            if tid and gp and pf and pa:
                rates[tid] = {"off": pf / gp, "def": pa / gp}
    except Exception:
        pass
    return rates


class ScoreboardAdapter(SportAdapter):
    """A league whose games come from an ESPN scoreboard and score normally."""

    espn_path = ""
    league_ppg = 22.0          # per team, per game
    sigma_total = 13.5         # sd of the game total
    sigma_margin = 13.5        # sd of the final margin
    home_edge = 1.5            # points added to the home side
    main_types = {"ML"}        # no player props wired up for these sports yet
    totals_types = {"GTO", "GTU", "TTO", "TTU"}

    def schedule(self, date_str=None):
        from datetime import datetime
        date_str = date_str or datetime.now().strftime("%Y-%m-%d")
        return scoreboard(self.espn_path, date_str)

    # ---- normalization ----

    def _competitors(self, game):
        comp = (game.get("competitions") or [{}])[0]
        home = away = {}
        for c in comp.get("competitors", []):
            if c.get("homeAway") == "home":
                home = c
            elif c.get("homeAway") == "away":
                away = c
        return comp, home, away

    def game_ctx(self, game):
        comp, home, away = self._competitors(game)
        status = comp.get("status") or game.get("status") or {}
        state = _STATE.get((status.get("type") or {}).get("state"), "Preview")
        period = int(status.get("period", 0) or 0)

        def score(c):
            try:
                return int(c.get("score") or 0)
            except (TypeError, ValueError):
                return 0

        def p1(c):
            ls = c.get("linescores") or []
            return ls[0].get("value") if ls else None

        h1, a1 = p1(home), p1(away)
        p1_done = period >= 2 and h1 is not None and a1 is not None
        return {"state": state, "period": period,
                "home_score": score(home), "away_score": score(away),
                "home_name": (home.get("team") or {}).get("displayName", ""),
                "away_name": (away.get("team") or {}).get("displayName", ""),
                "p1_done": p1_done,
                "p1_total": int((h1 or 0) + (a1 or 0)) if p1_done else None}

    # ---- model ----

    def _rates(self):
        if not hasattr(self, "_rates_cache"):
            self._rates_cache = standings_rates(self.espn_path, self.league_ppg)
        return self._rates_cache

    def _projected(self, home_id, away_id):
        rates = self._rates()
        base = {"off": self.league_ppg, "def": self.league_ppg}
        h, a = rates.get(str(home_id), base), rates.get(str(away_id), base)
        mu_home = (h["off"] + a["def"]) / 2 + self.home_edge / 2
        mu_away = (a["off"] + h["def"]) / 2 - self.home_edge / 2
        return mu_home, mu_away

    def build_candidates(self, games):
        cands, game_meta = [], {}
        for g in games:
            comp, home, away = self._competitors(g)
            if not (home and away):
                continue
            gid = self.game_id(g)
            hid = (home.get("team") or {}).get("id")
            aid = (away.get("team") or {}).get("id")
            hname = (home.get("team") or {}).get("displayName", "")
            aname = (away.get("team") or {}).get("displayName", "")
            mu_h, mu_a = self._projected(hid, aid)
            game_meta[gid] = {"home": hname, "away": aname,
                              "home_id": hid, "away_id": aid,
                              "mu_home": round(mu_h, 1), "mu_away": round(mu_a, 1),
                              "mu_total": round(mu_h + mu_a, 1)}
            label = f"{aname} @ {hname}"
            # P(home wins) = P(margin > 0), margin ~ Normal(mu_h - mu_a, sigma)
            p_home = p_over_normal(0, mu_h - mu_a, self.sigma_margin)
            side, p = ((hname, p_home) if p_home >= 0.5 else (aname, 1 - p_home))
            p = max(0.30, min(0.75, p))
            cands.append({"id": f"ML{gid}", "type": "ML", "game_pk": gid,
                          "pick": f"{side} ML", "game": label,
                          "p": round(p, 3), "odds": implied_odds(p),
                          "odds_src": "model",
                          "why": f"proj {mu_h:.1f}-{mu_a:.1f}"})
        return cands, game_meta

    def build_totals_candidates(self, game_meta):
        cands = []
        for gid, m in game_meta.items():
            label = f'{m["away"]} @ {m["home"]}'
            self._emit(cands, gid, label, "GT", m["mu_total"], self.sigma_total,
                       f'proj total {m["mu_total"]}')
            for side in ("home", "away"):
                self._emit(cands, gid, label, "TT", m[f"mu_{side}"],
                           self.sigma_total / 1.41,
                           f'proj {m[f"mu_{side}"]}', side=side, team=m[side])
        return cands

    def _emit(self, cands, gid, label, kind, mu, sigma, why, side=None, team=None):
        line = round(mu * 2) / 2
        line = line + 0.5 if line == int(line) else line
        po = p_over_normal(line, mu, sigma)
        suffix = side[0] if side else ""
        for type_, p, word in ((f"{kind}O", po, "Over"),
                               (f"{kind}U", 1 - po, "Under")):
            if p < TOTALS_MIN_P:
                continue
            pick = (f"{team} {word.lower()} {line}" if team
                    else f"{word} {line} points")
            cands.append({"id": f"{type_}{gid}{suffix}", "type": type_,
                          "game_pk": gid, "pick": pick, "game": label,
                          "p": round(p, 3), "odds": implied_odds(p),
                          "odds_src": "model", "line": line, "lam": mu,
                          "sigma": sigma, "why": why,
                          **({"side": side} if side else {})})
            return

    def _live_total_prob(self, leg, ctx, t):
        """Normal-scale version of the base class's remaining-scoring estimate."""
        if t in ("GTO", "GTU"):
            scored = ctx["home_score"] + ctx["away_score"]
        else:
            scored = (ctx["home_score"] if leg.get("side") == "home"
                      else ctx["away_score"])
        left = max(0.0, (self.regulation_periods - ctx["period"])
                   / self.regulation_periods)
        mu_rem = leg.get("lam", self.league_ppg * 2) * left
        sigma_rem = max(0.5, leg.get("sigma", self.sigma_total) * (left ** 0.5))
        po = p_over_normal(leg["line"] - scored, mu_rem, sigma_rem)
        return po if t in ("GTO", "TTO") else 1 - po
