"""Adapter conformance plus settlement for each sport's own game shape."""

import pytest

from parlay_engine.sports import all_adapters, get_adapter
from parlay_engine.sports.base import SportAdapter

from conftest import espn_game, make_game, make_leg, nhl_game

ALL = ["mlb", "nfl", "nba", "nhl"]


@pytest.mark.parametrize("key", ALL)
def test_adapter_conformance(key):
    a = get_adapter(key)
    assert isinstance(a, SportAdapter)
    assert a.key == key and a.name and a.odds_sport_key
    assert a.main_types and a.totals_types
    # pool separation is only meaningful if the pools are actually disjoint
    assert not (a.main_types & a.totals_types)
    assert "ML" in a.main_types and "ML" not in a.totals_types
    assert a.regulation_periods >= 3
    lo, hi = a.crunch_periods
    assert 0 < lo <= hi <= a.regulation_periods


def test_registry_covers_every_sport():
    assert sorted(all_adapters()) == sorted(ALL)


@pytest.mark.parametrize("key", ALL)
def test_legal_types_by_family(key):
    a = get_adapter(key)
    assert a.legal_types("TOTALS") == a.totals_types
    assert a.legal_types("MAIN") == a.main_types


# --------------------------------------------------------------------
# game_ctx normalization
# --------------------------------------------------------------------

def test_mlb_game_ctx():
    ctx = get_adapter("mlb").game_ctx(
        make_game(th=5, ta=3, inning=9, first_home=1, first_away=0))
    assert ctx["state"] == "Final" and ctx["period"] == 9
    assert ctx["home_score"] == 5 and ctx["away_score"] == 3
    assert ctx["p1_done"] and ctx["p1_total"] == 1


def test_espn_game_ctx():
    ctx = get_adapter("nba").game_ctx(espn_game(hs=110, as_=105, h1=28, a1=25))
    assert ctx["state"] == "Final" and ctx["period"] == 4
    assert ctx["home_score"] == 110 and ctx["away_score"] == 105
    assert ctx["home_name"] == "Boston Celtics"
    assert ctx["p1_done"] and ctx["p1_total"] == 53
    live = get_adapter("nfl").game_ctx(espn_game(state="in", period=1))
    assert live["state"] == "Live" and not live["p1_done"]
    pre = get_adapter("nfl").game_ctx(espn_game(state="pre", period=0))
    assert pre["state"] == "Preview"


def test_nhl_game_ctx():
    ctx = get_adapter("nhl").game_ctx(nhl_game(hs=4, as_=2, h1=1, a1=0))
    assert ctx["state"] == "Final" and ctx["period"] == 3
    assert ctx["home_score"] == 4 and ctx["away_score"] == 2
    assert ctx["home_name"] == "Boston Bruins"
    assert ctx["p1_done"] and ctx["p1_total"] == 1


# --------------------------------------------------------------------
# Shared settlement, exercised through each sport's shape
# --------------------------------------------------------------------

def test_settle_moneyline_every_sport():
    cases = [(get_adapter("mlb"), make_game(th=5, ta=3), "Boston Red Sox",
              "New York Yankees"),
             (get_adapter("nba"), espn_game(hs=110, as_=105), "Boston Celtics",
              "Miami Heat"),
             (get_adapter("nhl"), nhl_game(hs=4, as_=2), "Boston Bruins",
              "Montreal Canadiens")]
    for sport, game, winner, loser in cases:
        L = make_leg("ML", pk=sport.game_id(game), pick=f"{winner} ML")
        assert sport.settle_leg(L, game, {}) and L["status"] == "WON"
        L = make_leg("ML", pk=sport.game_id(game), pick=f"{loser} ML")
        assert sport.settle_leg(L, game, {}) and L["status"] == "LOST"


def test_settle_totals_every_sport():
    nba, nhl = get_adapter("nba"), get_adapter("nhl")
    g = espn_game(hs=110, as_=105)                      # total 215
    L = make_leg("GTO", pk="401", line=210.5)
    assert nba.settle_leg(L, g, {}) and L["status"] == "WON"
    L = make_leg("GTU", pk="401", line=210.5)
    assert nba.settle_leg(L, g, {}) and L["status"] == "LOST"

    g = nhl_game(hs=4, as_=2)                           # total 6
    L = make_leg("GTU", pk=2024020001, line=6.5)
    assert nhl.settle_leg(L, g, {}) and L["status"] == "WON"
    L = make_leg("TTO", pk=2024020001, line=3.5, side="home")
    assert nhl.settle_leg(L, g, {}) and L["status"] == "WON"


def test_settle_first_period_generic():
    nhl = get_adapter("nhl")
    quiet = nhl_game(state="LIVE", period=2, h1=0, a1=0)
    L = make_leg("P1U", pk=2024020001, line=0.5)
    assert nhl.settle_leg(L, quiet, {}) and L["status"] == "WON"
    loud = nhl_game(state="LIVE", period=2, h1=1, a1=1)
    L = make_leg("P1U", pk=2024020001, line=1.5)
    assert nhl.settle_leg(L, loud, {}) and L["status"] == "LOST"
    L = make_leg("P1O", pk=2024020001, line=1.5)
    assert nhl.settle_leg(L, loud, {}) and L["status"] == "WON"


def test_over_clinches_early_under_only_busts():
    """An over can be decided mid-game; an under can only lose mid-game."""
    nba = get_adapter("nba")
    live = espn_game(state="in", period=3, hs=80, as_=75)   # 155 so far
    L = make_leg("GTO", pk="401", line=150.5)
    assert nba.settle_leg(L, live, {}) and L["status"] == "WON"
    L = make_leg("GTU", pk="401", line=200.5)
    assert not nba.settle_leg(L, live, {})                  # still alive
    assert L["status"] == "PENDING"


# --------------------------------------------------------------------
# Live win probability
# --------------------------------------------------------------------

@pytest.mark.parametrize("key", ALL)
def test_live_win_prob_bounds_and_direction(key):
    a = get_adapter(key)
    ctx = {"period": a.regulation_periods}
    assert a.live_win_prob(0, 0, ctx) == pytest.approx(0.5)
    leading = a.live_win_prob(3, 0, ctx)
    trailing = a.live_win_prob(0, 3, ctx)
    assert leading > 0.5 > trailing
    assert 0.03 <= a.live_win_prob(99, 0, ctx) <= 0.97
    assert 0.03 <= a.live_win_prob(0, 99, ctx) <= 0.97


def test_a_lead_is_worth_more_later():
    a = get_adapter("mlb")
    early = a.live_win_prob(2, 0, {"period": 2})
    late = a.live_win_prob(2, 0, {"period": 9})
    assert late > early


def test_mlb_live_prob_unchanged_from_v2():
    """The original formula, preserved through the generalization."""
    a = get_adapter("mlb")
    assert a.live_win_prob(4, 2, {"period": 6}) == pytest.approx(
        0.5 + 2 * 0.08 * (1 + 6 / 9))
