"""How much to put on a ticket.

Flat staking is the default and what actually ships. The Kelly path is
implemented and tested but opt-in, because Kelly on a parlay needs the true
joint probability of the legs and we only have the product of the marginals.
For legs from different games that product is a fair approximation; for two
legs off the same game it is not — a game Over and a team-total Over move
together, so the product understates the real probability, while an Over
paired with an Under of the same game overstates it. We apply a blunt haircut
when a ticket doubles up on a game and treat the result as an estimate, not a
number to bet the bankroll on.
"""

from .config import (CORR_HAIRCUT, KELLY_FRACTION, MAX_STAKE_PCT, STAKE,
                     STAKE_MODE)


def parlay_prob(legs):
    """Product of leg probabilities — independence assumed. See module note."""
    p = 1.0
    for leg in legs:
        p *= leg["p"]
    return p


def repeats_a_game(legs):
    seen = set()
    for leg in legs:
        pk = leg.get("game_pk")
        if pk in seen:
            return True
        seen.add(pk)
    return False


def kelly_fraction(p, decimal_odds):
    """Full-Kelly share of bankroll. Negative or zero means no bet."""
    b = decimal_odds - 1
    if b <= 0:
        return 0.0
    return (p * b - (1 - p)) / b


def stake_for(legs, combined_odds, balance, mode=None):
    """Stake for one ticket, rounded to the cent.

    Flat mode ignores the bankroll entirely. Kelly mode returns 0.0 when the
    model sees no edge, so a no-edge ticket is skipped rather than min-bet.
    """
    mode = mode or STAKE_MODE
    if mode != "kelly":
        return STAKE

    p = parlay_prob(legs)
    f = kelly_fraction(p, combined_odds)
    if f <= 0:
        return 0.0
    if repeats_a_game(legs):
        f *= CORR_HAIRCUT
    stake = KELLY_FRACTION * f * balance
    ceiling = MAX_STAKE_PCT * balance
    if stake < STAKE:                       # below the floor: bet the floor
        stake = STAKE
    return round(min(stake, max(ceiling, STAKE)), 2)
