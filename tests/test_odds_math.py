"""Pure probability/odds helpers: _odds, pois_cdf, p_over."""

import math

import pytest


def test_odds_basic(engine):
    # 1 / 0.5 / 1.05 = 1.9047... -> 1.9
    assert engine._odds(0.5) == 1.9


def test_odds_clamps_high_prob(engine):
    # p >= 0.97 is clamped to 0.97 so odds never collapse below ~0.98
    assert engine._odds(1.0) == engine._odds(0.97)
    assert engine._odds(1.0) == round(1 / 0.97 / engine.VIG, 2)


def test_odds_clamps_low_prob(engine):
    # p <= 0.01 is clamped to 0.01 so odds never blow up to infinity
    assert engine._odds(0.0) == engine._odds(0.01)
    assert engine._odds(0.0) == round(1 / 0.01 / engine.VIG, 2)


def test_odds_prop_vig_is_higher(engine):
    # Heavier prop vig produces shorter (smaller) odds than the standard vig.
    assert engine._odds(0.5, engine.VIG_PROPS) < engine._odds(0.5, engine.VIG)


def test_pois_cdf_zero_runs(engine):
    # P(X <= 0) for Poisson(lam) is exp(-lam)
    for lam in (0.5, 2.0, 4.4):
        assert engine.pois_cdf(0, lam) == pytest.approx(math.exp(-lam))


def test_pois_cdf_negative_k(engine):
    assert engine.pois_cdf(-1, 3.0) == 0.0


def test_pois_cdf_is_monotonic(engine):
    vals = [engine.pois_cdf(k, 5.0) for k in range(0, 25)]
    assert vals == sorted(vals)
    assert vals[-1] == pytest.approx(1.0, abs=1e-3)


def test_p_over_half_line(engine):
    # P(X > 0.5) = 1 - P(X <= 0) = 1 - exp(-lam)
    lam = 2.0
    assert engine.p_over(0.5, lam) == pytest.approx(1 - math.exp(-lam))


def test_p_over_in_unit_interval(engine):
    for line in (0.5, 1.5, 8.5):
        p = engine.p_over(line, 4.0)
        assert 0.0 <= p <= 1.0
