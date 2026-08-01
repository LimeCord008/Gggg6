"""Constants, park factors, and file paths."""

PAPER_MODE = True

# ---- Staking -------------------------------------------------------
# Flat stakes by default. The Kelly path exists and is tested, but it prices
# a parlay as the product of independent leg probabilities, which is wrong
# for same-game legs — so it stays opt-in. See staking.py.
STAKE = 0.25
STAKE_MODE = "flat"              # "flat" | "kelly"
KELLY_FRACTION = 0.25            # quarter Kelly when STAKE_MODE == "kelly"
MAX_STAKE_PCT = 0.02             # ceiling per ticket, as a share of bankroll
CORR_HAIRCUT = 0.75              # edge multiplier when a ticket doubles up a game

BANKROLL_START = 50.00
DAILY_LOSS_LIMIT = 2.00          # stop placing once today's realized P/L breaches this

MAX_MAIN_TICKETS = 3
MAX_TOTALS_TICKETS = 3
LEGS_MIN, LEGS_MAX = 3, 10
ODDS_WINDOW = (10.0, 330.0)
MAX_LEGS_PER_GAME = 2

CRUNCH_MAX_PER_DAY = 2
CRUNCH_LEGS = (3, 5)
CRUNCH_ODDS = (3.0, 60.0)        # leaders are low-odds legs; window is lower

CASHOUT_MULT = 4.0
TRAIL_ARM_MULT = 2.0
TRAIL_PCT = 0.30
CASHOUT_HAIRCUT = 0.93
MONITOR_SECONDS = 30
SLATE_BUILD_LEAD_MIN = 75
TXN_LOOKBACK_DAYS = 3

CLAUDE_MODEL = "claude-haiku-4-5-20251001"
VIG, VIG_PROPS = 1.05, 1.10
LEAGUE_RPG = 4.5
TOTALS_MIN_P = 0.57              # "very accurately": only strong model signals
MIN_EDGE = 0.03                  # required model-vs-book edge once a leg is book-priced

# ---- Score distributions -------------------------------------------
# var = mu + mu^2/r. r=4 puts MLB team-run variance near 2x the mean, which
# is roughly what the league-wide distribution shows. This is the first knob
# to tune if backtest calibration skews in the tails.
NB_DISPERSION_R = 4.0
PMF_MAX = 30                     # score vector length for convolution

ENABLED_SPORTS = ["mlb"]         # add "nhl", "nba", "nfl" to run them too

MLB = "https://statsapi.mlb.com/api/v1"
ESPN = "https://site.api.espn.com/apis/site/v2/sports/baseball/mlb"
ESPN_BASE = "https://site.api.espn.com/apis/site/v2/sports"
NHL_API = "https://api-web.nhle.com/v1"

# The Odds API (live sportsbook prices) — free tier, key via ODDS_API_KEY
ODDS_API = "https://api.the-odds-api.com/v4"
ODDS_SPORT = "baseball_mlb"
ODDS_REGIONS = "us"
ODDS_MARKETS = "h2h,totals"

TICKETS_FILE = "parlay_tickets.json"
LOG_FILE = "parlay_log.csv"
STATE_FILE = "parlay_state.json"
REPORT_FILE = "parlay_report.json"
BANKROLL_FILE = "parlay_bankroll.json"

TOTALS_TYPES = {"NRFI", "YRFI", "F1O", "F1U", "GTO", "GTU", "TTO", "TTU",
                "P1O", "P1U"}
MAIN_TYPES = {"ML", "K", "HR"}

PARK_HR = {
    "Coors Field": 1.30, "Great American Ball Park": 1.20,
    "Yankee Stadium": 1.12, "Citizens Bank Park": 1.10,
    "Globe Life Field": 1.05, "Sutter Health Park": 1.10,
    "Las Vegas Ballpark": 1.25,
    "Oracle Park": 0.82, "T-Mobile Park": 0.88,
    "Petco Park": 0.90, "loanDepot park": 0.90,
}
# Run-scoring park factors are milder than HR factors
PARK_RUNS = {
    "Coors Field": 1.18, "Great American Ball Park": 1.08,
    "Yankee Stadium": 1.04, "Citizens Bank Park": 1.04,
    "Las Vegas Ballpark": 1.12, "Sutter Health Park": 1.05,
    "Oracle Park": 0.92, "T-Mobile Park": 0.94,
    "Petco Park": 0.94, "loanDepot park": 0.94,
}
