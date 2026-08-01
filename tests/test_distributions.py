import math

import pytest

from parlay_engine.utils import (convolve, devig_pair, implied_odds, nb_pmf,
                                 p_over, p_over_normal, p_over_pmf, pmf_vector,
                                 pois_cdf)


def moments(pmf):
    mean = sum(k * p for k, p in enumerate(pmf))
    var = sum((k - mean) ** 2 * p for k, p in enumerate(pmf))
    return mean, var


def test_nb_matches_its_stated_moments():
    mu, r = 4.5, 4.0
    mean, var = moments(pmf_vector(mu, r, 80))
    assert mean == pytest.approx(mu, abs=0.01)
    # the whole point of NB over Poisson: var = mu + mu^2/r, not var = mu
    assert var == pytest.approx(mu + mu * mu / r, abs=0.05)
    assert var / mean > 2.0


def test_nb_collapses_to_poisson_as_dispersion_grows():
    mu = 4.5
    mean, var = moments(pmf_vector(mu, 1e7, 80))
    assert mean == pytest.approx(mu, abs=0.01)
    assert var == pytest.approx(mu, abs=0.02)
    assert nb_pmf(3, mu, 1e9) == pytest.approx(
        math.exp(-mu) * mu ** 3 / 6, rel=1e-3)


def test_nb_edge_cases():
    assert nb_pmf(-1, 4.0) == 0.0
    assert nb_pmf(2, 0.0) == 0.0
    assert sum(pmf_vector(3.0)) == pytest.approx(1.0)


def test_convolution_adds_means_and_conserves_mass():
    a, b = pmf_vector(4.6), pmf_vector(4.2)
    total = convolve(a, b)
    mean, _ = moments(total)
    assert sum(total) == pytest.approx(1.0)
    assert mean == pytest.approx(8.8, abs=0.02)


def test_convolution_matches_brute_force():
    a, b = pmf_vector(1.2, 4.0, 12), pmf_vector(0.9, 4.0, 12)
    got = convolve(a, b)
    for k in range(6):
        want = sum(a[i] * b[k - i] for i in range(k + 1))
        assert got[k] == pytest.approx(want)


def test_nb_has_fatter_tails_than_poisson():
    """The mispricing this replaces: Poisson under-weights blowouts and
    shutouts alike at the same mean."""
    mu = 8.8
    total = convolve(pmf_vector(4.6), pmf_vector(4.2))
    assert p_over_pmf(12.5, total) > 1 - pois_cdf(12, mu)
    assert sum(total[:3]) > pois_cdf(2, mu)


def test_p_over_pmf_half_lines():
    pmf = [0.2, 0.3, 0.5]
    assert p_over_pmf(0.5, pmf) == pytest.approx(0.8)
    assert p_over_pmf(1.5, pmf) == pytest.approx(0.5)
    assert p_over_pmf(9.5, pmf) == 0.0


def test_poisson_helpers_still_correct():
    assert pois_cdf(-1, 4.0) == 0.0
    assert pois_cdf(0, 2.0) == pytest.approx(math.exp(-2.0))
    assert p_over(0.5, 1.3) == pytest.approx(1 - math.exp(-1.3))


def test_normal_tail():
    assert p_over_normal(45, 45, 13.5) == pytest.approx(0.5)
    assert p_over_normal(58.5, 45, 13.5) == pytest.approx(0.1587, abs=0.002)
    assert p_over_normal(10, 45, 0) == 1.0          # degenerate sigma
    assert p_over_normal(50, 45, 0) == 0.0


def test_odds_helpers():
    assert implied_odds(0.5) == round(1 / 0.5 / 1.05, 2)
    assert implied_odds(0.001) == round(1 / 0.01 / 1.05, 2)   # p floored
    assert implied_odds(0.999) == round(1 / 0.97 / 1.05, 2)   # p capped
    assert devig_pair(2.0, 2.0) == pytest.approx(0.5)
    assert devig_pair(1.5, 3.0) == pytest.approx(2 / 3)
