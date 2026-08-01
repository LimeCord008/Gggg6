import math

import pytest

import parlay_engine.model as model
from parlay_engine.utils import implied_odds, p_over, pois_cdf


def test_poisson_basics():
    assert pois_cdf(-1, 4.0) == 0.0
    assert pois_cdf(0, 2.0) == pytest.approx(math.exp(-2.0))
    # P(X > 0.5) == 1 - P(X = 0)
    assert p_over(0.5, 1.3) == pytest.approx(1 - math.exp(-1.3))
    # CDF is monotone in k
    assert pois_cdf(5, 4.5) < pois_cdf(8, 4.5) <= 1.0


def test_implied_odds_bounds():
    assert implied_odds(0.5) == round(1 / 0.5 / 1.05, 2)
    assert implied_odds(0.001) == round(1 / 0.01 / 1.05, 2)   # p floor 0.01
    assert implied_odds(0.999) == round(1 / 0.97 / 1.05, 2)   # p cap 0.97
    assert implied_odds(0.5, 1.10) < implied_odds(0.5, 1.05)  # more vig, worse


def test_game_run_model(monkeypatch):
    rates = {111: {"off": 5.0, "def": 4.0, "recent_off": 6.0},
             147: {"off": 4.0, "def": 5.0, "recent_off": 3.0}}
    monkeypatch.setattr(model, "team_run_rates", lambda tid: rates[tid])
    meta = {"venue": "Coors Field", "home_id": 111, "away_id": 147,
            "hs": {"era": 3.0}, "as": {"era": 5.5}}
    mod = model.game_run_model(meta)
    assert mod["lam_total"] == pytest.approx(
        mod["lam_home"] + mod["lam_away"], abs=0.02)
    assert mod["lam_first"] == pytest.approx(mod["lam_total"] / 9 * 1.15, abs=0.01)
    assert mod["park_runs"] == 1.18
    # neutral park scores lower than Coors with identical inputs
    meta2 = {**meta, "venue": "Nowhere Park"}
    assert model.game_run_model(meta2)["lam_total"] < mod["lam_total"]


def test_totals_candidates_from_fixed_lambdas(monkeypatch):
    fixed = {"lam_home": 2.0, "lam_away": 1.5, "lam_total": 3.5,
             "lam_first": 0.4, "park_runs": 1.0, "form": "test"}
    monkeypatch.setattr(model, "game_run_model", lambda m: fixed)
    meta = {1: {"home": "Boston Red Sox", "away": "New York Yankees",
                "home_id": 111, "away_id": 147, "venue": "", "pf": 1.0,
                "hs": {"era": 3.0}, "as": {"era": 4.0}}}
    cands = model.build_totals_candidates(meta)
    types = {c["type"]: c for c in cands}
    # lam_total 3.5 -> line 3.5, p_over = 1 - cdf(3, 3.5) = 0.463 -> GTU at 0.537?
    # 0.537 < 0.57 -> neither game-total side clears the bar
    assert "GTO" not in types and "GTU" not in types
    # lam1 = 0.4: NRFI p = exp(-0.4) = 0.670 >= 0.58 -> emitted
    assert types["NRFI"]["p"] == pytest.approx(math.exp(-0.4), abs=0.001)
    # F1U p = exp(-0.4)*(1.4) = 0.938 >= 0.85 -> glue leg emitted
    assert types["F1U"]["p"] == pytest.approx(math.exp(-0.4) * 1.4, abs=0.001)
    assert "YRFI" not in types and "F1O" not in types
    assert all(c["odds_src"] == "model" for c in cands)
    # a moneyline can never come out of the totals builder
    assert all(c["type"] != "ML" for c in cands)
