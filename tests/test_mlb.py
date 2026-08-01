"""MLB run model: distributions, bullpen split, lineup strength, candidates."""

import pytest

import parlay_engine.sports.mlb as mlb
from parlay_engine.sports.mlb import _half_line, _p_side_wins, game_run_model
from parlay_engine.utils import pmf_vector

RATES = {111: {"off": 5.0, "def": 4.0, "recent_off": 6.0},
         147: {"off": 4.0, "def": 5.0, "recent_off": 3.0}}


@pytest.fixture
def stubbed(monkeypatch):
    monkeypatch.setattr(mlb, "team_run_rates", lambda tid: RATES[tid])
    monkeypatch.setattr(mlb, "bullpen_era", lambda tid: 4.30)
    monkeypatch.setattr(mlb, "lineup_strength", lambda g, s, t: 1.0)


def meta(venue="", hs_era=3.5, as_era=3.5, hs_ip=5.2, as_ip=5.2):
    return {"venue": venue, "home_id": 111, "away_id": 147,
            "hs": {"era": hs_era, "ip_per_start": hs_ip},
            "as": {"era": as_era, "ip_per_start": as_ip},
            "home": "Boston Red Sox", "away": "New York Yankees"}


def test_half_line_never_lands_on_a_whole_number():
    assert _half_line(8.0) == 8.5
    assert _half_line(8.4) == 8.5
    assert _half_line(8.6) == 8.5
    assert _half_line(9.3) == 9.5


def test_model_shape_and_consistency(stubbed):
    mod = game_run_model(meta())
    assert mod["lam_total"] == pytest.approx(
        mod["lam_home"] + mod["lam_away"], abs=0.02)
    assert sum(mod["pmf_total"]) == pytest.approx(1.0)
    mean = sum(k * p for k, p in enumerate(mod["pmf_total"]))
    assert mean == pytest.approx(mod["lam_total"], abs=0.05)
    assert 0.0 < mod["p_home_win"] < 1.0


def test_park_factor_moves_run_expectation(stubbed):
    coors = game_run_model(meta(venue="Coors Field"))
    petco = game_run_model(meta(venue="Petco Park"))
    assert coors["lam_total"] > petco["lam_total"]
    assert coors["park_runs"] == 1.18 and petco["park_runs"] == 0.94


def test_better_opposing_starter_suppresses_runs(stubbed):
    """The away starter's ERA drives what the HOME side is expected to score."""
    ace = game_run_model(meta(as_era=2.20))
    batting_practice = game_run_model(meta(as_era=6.00))
    assert ace["lam_home"] < batting_practice["lam_home"]


def test_bullpen_matters_and_short_starts_lean_on_it(monkeypatch):
    monkeypatch.setattr(mlb, "team_run_rates", lambda tid: RATES[tid])
    monkeypatch.setattr(mlb, "lineup_strength", lambda g, s, t: 1.0)

    monkeypatch.setattr(mlb, "bullpen_era", lambda tid: 2.50)
    good_pen = game_run_model(meta(as_era=3.50))
    monkeypatch.setattr(mlb, "bullpen_era", lambda tid: 6.00)
    bad_pen = game_run_model(meta(as_era=3.50))
    assert bad_pen["lam_home"] > good_pen["lam_home"]

    # an opener who goes 3 innings hands more of the game to that bad pen
    short = game_run_model(meta(as_era=3.50, as_ip=3.0))
    deep = game_run_model(meta(as_era=3.50, as_ip=7.0))
    assert short["lam_home"] > deep["lam_home"]


def test_lineup_strength_scales_offense(monkeypatch):
    monkeypatch.setattr(mlb, "team_run_rates", lambda tid: RATES[tid])
    monkeypatch.setattr(mlb, "bullpen_era", lambda tid: 4.30)
    monkeypatch.setattr(mlb, "lineup_strength",
                        lambda g, side, t: 1.15 if side == "home" else 1.0)
    strong = game_run_model(meta(), game={})
    monkeypatch.setattr(mlb, "lineup_strength", lambda g, side, t: 1.0)
    neutral = game_run_model(meta(), game={})
    assert strong["lam_home"] > neutral["lam_home"]
    assert strong["lam_away"] == pytest.approx(neutral["lam_away"])


def test_first_inning_is_above_an_average_inning(stubbed):
    mod = game_run_model(meta())
    assert mod["lam_first"] == pytest.approx(
        mod["lam_total"] / 9 * mlb.FIRST_INNING_BOOST, abs=0.02)
    assert mod["pmf_first"][0] > 0.25          # NRFI is a real possibility


def test_p_side_wins_splits_ties():
    """Two identical distributions must be a coin flip once ties are split."""
    a = pmf_vector(4.5)
    assert _p_side_wins(a, a) == pytest.approx(0.5, abs=1e-9)
    strong, weak = pmf_vector(6.0), pmf_vector(3.0)
    assert _p_side_wins(strong, weak) > 0.5
    assert _p_side_wins(strong, weak) + _p_side_wins(weak, strong) == \
        pytest.approx(1.0, abs=1e-9)


def test_totals_candidates_never_contain_a_moneyline(stubbed):
    m = meta()
    m["model"] = game_run_model(m)
    cands = mlb.ADAPTER.build_totals_candidates({1: m})
    assert cands, "expected at least one totals candidate"
    assert all(c["type"] != "ML" for c in cands)
    assert all(c["type"] in mlb.ADAPTER.totals_types for c in cands)
    assert all(c["odds_src"] == "model" for c in cands)
    assert all(c["p"] >= 0.20 for c in cands)


def test_only_the_stronger_side_of_a_line_is_offered(stubbed):
    m = meta()
    m["model"] = game_run_model(m)
    cands = mlb.ADAPTER.build_totals_candidates({1: m})
    types = [c["type"] for c in cands]
    assert not ("GTO" in types and "GTU" in types)
    for side in ("h", "a"):
        ids = [c["id"] for c in cands if c["id"].endswith(side)]
        assert len(ids) == len(set(ids))


def test_team_total_picks_name_the_team(stubbed):
    m = meta()
    m["model"] = game_run_model(m)
    cands = mlb.ADAPTER.build_totals_candidates({1: m})
    for c in cands:
        if c["type"] in ("TTO", "TTU"):
            assert c["side"] in ("home", "away")
            assert m[c["side"]] in c["pick"]
            assert "runs" in c["pick"]
