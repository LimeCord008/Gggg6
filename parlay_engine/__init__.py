"""
PARLAY ENGINE v3 — three ticket families, rug-pull monitor, kill switch
=======================================================================
TICKET FAMILIES (pools are disjoint — cross-mixing is impossible):
  MAIN   — moneylines, K props, HR props.            Max 3, window 10x-330x
  TOTALS — first-inning scores (0.5 / 1.5 lines),    Max 3, window 10x-330x
           game totals, team totals. NEVER contains
           a moneyline leg — hard rule, enforced by
           pool separation AND the validator.
  CRUNCH — live tickets built ONLY from close games  Max 2/day, window 3x-60x
           (within 1 run) in innings 5-9: low-odds
           legs on the current leaders, parlayed for
           the multiplier.

All tickets: $0.10 stake, 3-10 legs (CRUNCH: 3-5). Worst case per slate:
8 tickets = $0.80 at risk.

DEEP-ANALYSIS TOTALS MODEL (this is what feeds "how many runs"):
  - Blends season + last-7-games runs scored/allowed per team
  - Adjusts for opposing starter (ERA-scaled) and park run factor
  - Produces lambda (expected runs) per side -> Poisson probabilities
    for game totals, team totals, and 1st-inning lines
    (1st inning runs ~15% above an average inning — top of the order)
  - Only emits a totals candidate when model probability >= ~0.57,
    except cheap "glue" legs (e.g. U1.5 runs 1st) used to fill tickets

ODDS: with ODDS_API_KEY set, moneylines and game totals are priced from
live sportsbook consensus (The Odds API) and tagged odds_src="book";
everything else keeps model-implied placeholder odds (odds_src="model").

RUG PULL: every 30s, cash at 4x stake or trail 30% off peak (arms at 2x).
KILL: kill() voids everything — Ctrl+C and Telegram /kill.
PAPER mode default. ExecutionAdapter live calls remain a stub.

Run:      python -m parlay_engine
Grade:    python -m parlay_engine.grader
Backtest: python -m parlay_engine.backtest --days 7
Dashboard: python dashboard.py  (repo root)

Setup: pip install requests | Secrets: ANTHROPIC_API_KEY
(+ optional: TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, ODDS_API_KEY)
Telegram: /tickets /parlay_report /kill
"""
