"""NBA adapter — ESPN scoreboard, normal scoring model."""

from . import register
from ._scoreboard import ScoreboardAdapter


class NbaAdapter(ScoreboardAdapter):
    key, name = "nba", "NBA"
    odds_sport_key = "basketball_nba"
    espn_path = "basketball/nba"

    league_ppg = 114.0
    sigma_total = 12.0
    sigma_margin = 12.0
    home_edge = 2.5

    regulation_periods = 4
    live_lead_weight = 0.022        # per point of lead, per quarter elapsed
    crunch_periods = (4, 4)
    crunch_max_diff = 6


ADAPTER = register(NbaAdapter())
