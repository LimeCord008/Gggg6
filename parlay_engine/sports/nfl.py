"""NFL adapter — ESPN scoreboard, normal scoring model.

Weekly rather than daily: daily_slate is False, so the engine checks for a
slate every day but only finds games on game days.
"""

from . import register
from ._scoreboard import ScoreboardAdapter


class NflAdapter(ScoreboardAdapter):
    key, name = "nfl", "NFL"
    odds_sport_key = "americanfootball_nfl"
    espn_path = "football/nfl"

    league_ppg = 22.5
    sigma_total = 13.5
    sigma_margin = 13.5
    home_edge = 1.5

    regulation_periods = 4
    live_lead_weight = 0.035        # per point of lead, per quarter elapsed
    crunch_periods = (4, 4)         # 4th quarter only
    crunch_max_diff = 7             # a one-score game
    daily_slate = False


ADAPTER = register(NflAdapter())
