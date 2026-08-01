import pytest

from parlay_engine.config import (CORR_HAIRCUT, KELLY_FRACTION, MAX_STAKE_PCT,
                                  STAKE)
from parlay_engine.staking import (kelly_fraction, parlay_prob, repeats_a_game,
                                   stake_for)

from conftest import make_leg


def legs(*specs):
    return [make_leg("ML", pk=pk, p=p, odds=o) for pk, p, o in specs]


def test_parlay_prob_is_the_product():
    assert parlay_prob(legs((1, 0.5, 2.0), (2, 0.4, 2.5))) == pytest.approx(0.2)


def test_repeats_a_game():
    assert not repeats_a_game(legs((1, 0.6, 2.0), (2, 0.6, 2.0)))
    assert repeats_a_game(legs((1, 0.6, 2.0), (1, 0.6, 2.0)))


def test_kelly_fraction_math():
    # p=0.6 at even money: f = (0.6*1 - 0.4)/1 = 0.2
    assert kelly_fraction(0.6, 2.0) == pytest.approx(0.2)
    assert kelly_fraction(0.5, 2.0) == pytest.approx(0.0)    # no edge
    assert kelly_fraction(0.4, 2.0) < 0                      # negative edge
    assert kelly_fraction(0.9, 1.0) == 0.0                   # no payout


def test_flat_mode_ignores_everything():
    """Flat is what ships: same stake regardless of edge or bankroll."""
    assert stake_for(legs((1, 0.9, 5.0)), 5.0, 500.0) == STAKE
    assert stake_for(legs((1, 0.1, 5.0)), 5.0, 10.0) == STAKE


def test_kelly_sizes_up_with_edge():
    # kept under the 2% cap so the sizing itself is what's being measured
    small = stake_for(legs((1, 0.51, 2.0)), 2.0, 100.0, mode="kelly")
    big = stake_for(legs((1, 0.53, 2.0)), 2.0, 100.0, mode="kelly")
    assert big > small
    assert small == pytest.approx(KELLY_FRACTION * 0.02 * 100.0, abs=0.01)


def test_kelly_respects_floor_and_ceiling():
    # Tiny edge would size below the floor -> floor wins
    assert stake_for(legs((1, 0.51, 2.0)), 2.0, 20.0, mode="kelly") == STAKE
    # Huge edge would size above the cap -> cap wins
    capped = stake_for(legs((1, 0.95, 3.0)), 3.0, 100.0, mode="kelly")
    assert capped == pytest.approx(MAX_STAKE_PCT * 100.0, abs=0.01)


def test_the_cap_binds_on_any_decent_edge():
    """Quarter-Kelly clears 2% of bankroll once the edge is real, so in
    practice the cap — not the Kelly math — sets the stake."""
    for p in (0.60, 0.75, 0.90):
        assert stake_for(legs((1, p, 2.0)), 2.0, 500.0, mode="kelly") == \
            pytest.approx(MAX_STAKE_PCT * 500.0, abs=0.01)


def test_kelly_declines_a_no_edge_ticket():
    assert stake_for(legs((1, 0.30, 2.0)), 2.0, 100.0, mode="kelly") == 0.0


def test_same_game_legs_get_a_haircut():
    # edge chosen to sit under the cap, so the haircut is visible
    spread = stake_for(legs((1, 0.55, 2.0), (2, 0.55, 2.0)), 4.0, 1000.0,
                       mode="kelly")
    same = stake_for(legs((1, 0.55, 2.0), (1, 0.55, 2.0)), 4.0, 1000.0,
                     mode="kelly")
    assert same < spread
    assert same == pytest.approx(spread * CORR_HAIRCUT, abs=0.02)


def test_kelly_scales_with_bankroll():
    small_roll = stake_for(legs((1, 0.7, 3.0)), 3.0, 100.0, mode="kelly")
    big_roll = stake_for(legs((1, 0.7, 3.0)), 3.0, 1000.0, mode="kelly")
    assert big_roll > small_roll
    assert big_roll == pytest.approx(
        min(KELLY_FRACTION * kelly_fraction(0.7, 3.0) * 1000.0,
            MAX_STAKE_PCT * 1000.0), abs=0.01)
