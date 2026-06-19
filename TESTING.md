# Testing

## Setup
```bash
pip install -r requirements-dev.txt
```

## Run the suite
```bash
pytest                                   # all tests
pytest --cov=parlay_engine_v2 --cov-report=term-missing   # with coverage
```

The tests need **no network and no API keys**. The engine reaches the outside
world only through its module-level `requests` object and the `claude_build`
call; `tests/fake_network.py` swaps both for fixture-backed fakes, and
`tests/conftest.py` redirects every file the engine writes into a tmp dir.

## Offline slate demo
To watch the whole pipeline (schedule → candidate builders → ticket architect →
validation/placement) run locally against fixtures instead of live MLB/ESPN:
```bash
python demo_offline.py
```
It places a MAIN ticket and shows TOTALS standing down (its safe favorites
can't multiply up to the 10x window floor — a real property of the config).

## What's covered
- **Pure math** (`_odds`, `pois_cdf`, `p_over`) — clamping and Poisson identities.
- **`contradictory`** — every contradiction pair, both orderings, team-total sides.
- **`validate_and_place`** — the money-critical gate: family/pool separation
  (no moneyline ever survives into TOTALS), per-game leg caps, contradiction
  filtering, leg-count and combined-odds windows, ticket cap, happy-path fields.
- **`update_leg`** — settlement for all eight leg types (ML, NRFI/YRFI,
  F1O/F1U, GTO/GTU, TTO/TTU, HR, K), plus `ticket_value`.
- **`claude_build`** — fenced-JSON parsing and the missing-key guard.
- **Integration** — a full `build_slate` proving the family pools stay disjoint.

## Not yet covered (next milestone)
The live-orchestration layer: `monitor_tick` (rug-pull / trailing-stop / dead /
won transitions), `crunch_scan`, `kill`, and the Telegram handlers. These need a
small amount of additional time-control/state scaffolding.
