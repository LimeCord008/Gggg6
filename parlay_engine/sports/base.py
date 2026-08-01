"""The SportAdapter contract plus the settlement logic every sport shares.

Only three things are genuinely sport-specific: where the schedule comes from,
how candidates are modeled, and how player props settle. Everything else —
moneylines, game totals, team totals, first-period markets — is the same
arithmetic once a game is normalized by game_ctx(), so it is implemented once
here and inherited.

game_ctx() must return:
    state             "Preview" | "Live" | "Final"
    period            current period/inning/quarter (0 before start)
    home_score, away_score
    home_name, away_name
    p1_done           has the first period finished
    p1_total          combined score in the first period, or None
"""

from ..config import (CRUNCH_LEGS, CRUNCH_MAX_PER_DAY, CRUNCH_ODDS, LEGS_MAX,
                      LEGS_MIN, MAIN_TYPES, ODDS_WINDOW, TOTALS_TYPES)

FIRST_PERIOD_TYPES = {"NRFI", "YRFI", "F1O", "F1U", "P1O", "P1U"}


class SportAdapter:
    # --- identity ---
    key = ""
    name = ""
    odds_sport_key = ""

    # --- what this sport is allowed to bet ---
    main_types = set(MAIN_TYPES)
    totals_types = set(TOTALS_TYPES)
    odds_window = ODDS_WINDOW
    legs_range = (LEGS_MIN, LEGS_MAX)
    total_unit = "points"            # how totals read in a pick string

    # --- live/crunch shape ---
    regulation_periods = 9
    live_lead_weight = 0.08          # win-prob per point of lead, per period
    crunch_periods = (5, 9)
    crunch_max_diff = 1
    crunch_legs = CRUNCH_LEGS
    crunch_odds = CRUNCH_ODDS
    crunch_max_per_day = CRUNCH_MAX_PER_DAY

    # --- daily vs weekly slates ---
    daily_slate = True

    # ================================================================
    # Required per sport
    # ================================================================

    def schedule(self, date_str):
        raise NotImplementedError

    def build_candidates(self, games):
        """-> (main_candidates, game_meta)"""
        raise NotImplementedError

    def build_totals_candidates(self, game_meta):
        raise NotImplementedError

    def game_ctx(self, game):
        raise NotImplementedError

    def game_id(self, game):
        return game.get("gamePk") or game.get("id")

    def boxscore(self, game_pk):
        """Only needed by sports that offer player props."""
        return None

    def settle_prop_leg(self, leg, game, ctx, box_cache):
        """Settle a sport-specific prop. Default: nothing to settle."""
        return False

    def prop_live_prob(self, leg, game, ctx, box_cache):
        """Optional in-play probability refresh for props."""
        return None

    # ================================================================
    # Shared
    # ================================================================

    def legal_types(self, family):
        return self.totals_types if family == "TOTALS" else self.main_types

    def live_win_prob(self, my, opp, ctx):
        frac = min(1.0, ctx["period"] / self.regulation_periods)
        p = 0.5 + (my - opp) * self.live_lead_weight * (1 + frac)
        return max(0.03, min(0.97, p))

    def team_is_home(self, leg, ctx):
        return ctx["home_name"] in leg["pick"]

    def settle_leg(self, leg, game, box_cache):
        """Resolve a leg to WON/LOST where the outcome is already decided.
        Returns True when the leg ends up settled."""
        ctx = self.game_ctx(game)
        t = leg["type"]
        final = ctx["state"] == "Final"
        total = ctx["home_score"] + ctx["away_score"]

        if t == "ML":
            if final:
                home_won = ctx["home_score"] > ctx["away_score"]
                leg["status"] = ("WON" if home_won == self.team_is_home(leg, ctx)
                                 else "LOST")

        elif t in FIRST_PERIOD_TYPES:
            if ctx["p1_done"]:
                p1 = ctx["p1_total"]
                if t in ("NRFI", "YRFI"):
                    scored = p1 > 0
                    leg["status"] = ("WON" if scored else "LOST") if t == "YRFI" \
                                    else ("LOST" if scored else "WON")
                else:
                    over = p1 > leg["line"]
                    under_type = t in ("F1U", "P1U")
                    leg["status"] = ("LOST" if over else "WON") if under_type \
                                    else ("WON" if over else "LOST")

        elif t in ("GTO", "GTU"):
            # An over can clinch mid-game; an under can only bust mid-game.
            if total > leg["line"]:
                leg["status"] = "WON" if t == "GTO" else "LOST"
            elif final:
                leg["status"] = "WON" if (t == "GTU") == (total < leg["line"]) \
                                else "LOST"

        elif t in ("TTO", "TTU"):
            runs = ctx["home_score"] if leg.get("side") == "home" else ctx["away_score"]
            if runs > leg["line"]:
                leg["status"] = "WON" if t == "TTO" else "LOST"
            elif final:
                leg["status"] = "WON" if (t == "TTU") == (runs < leg["line"]) \
                                else "LOST"

        else:
            return self.settle_prop_leg(leg, game, ctx, box_cache)

        return leg["status"] in ("WON", "LOST")

    def update_leg(self, leg, game, box_cache):
        """Settle if decided; otherwise refresh the in-play probability."""
        if self.settle_leg(leg, game, box_cache):
            return
        ctx = self.game_ctx(game)
        if ctx["state"] != "Live":
            return
        t = leg["type"]

        if t == "ML":
            home = self.team_is_home(leg, ctx)
            my, opp = ((ctx["home_score"], ctx["away_score"]) if home
                       else (ctx["away_score"], ctx["home_score"]))
            leg["p_now"] = self.live_win_prob(my, opp, ctx)

        elif t in ("GTO", "GTU", "TTO", "TTU"):
            leg["p_now"] = self._live_total_prob(leg, ctx, t)

        else:
            p = self.prop_live_prob(leg, game, ctx, box_cache)
            if p is not None:
                leg["p_now"] = p

    def _live_total_prob(self, leg, ctx, t):
        """Remaining-scoring estimate: scale the pre-game mean by the share of
        the game left, then ask for the runs still needed."""
        from ..utils import p_over_pmf, pmf_vector

        if t in ("GTO", "GTU"):
            scored = ctx["home_score"] + ctx["away_score"]
            mu_full = leg.get("lam", 8.8)
        else:
            scored = (ctx["home_score"] if leg.get("side") == "home"
                      else ctx["away_score"])
            mu_full = leg.get("lam", 4.4)
        left = max(0.0, (self.regulation_periods - ctx["period"])
                   / self.regulation_periods)
        mu_rem = mu_full * left
        need = leg["line"] - scored
        if mu_rem <= 0:
            po = 1.0 if need < 0 else 0.0
        else:
            po = p_over_pmf(need, pmf_vector(mu_rem))
        return po if t in ("GTO", "TTO") else 1 - po
