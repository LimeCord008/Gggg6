"""Leg-contradiction logic — guards against self-cancelling parlay legs."""

import pytest


def _leg(t, side=None):
    leg = {"type": t}
    if side is not None:
        leg["side"] = side
    return leg


@pytest.mark.parametrize("a,b", [
    ("GTO", "GTU"), ("YRFI", "NRFI"), ("F1O", "NRFI"),
    ("F1O", "F1U"), ("GTU", "F1O"), ("GTU", "TTO"),
])
def test_listed_pairs_contradict_both_orderings(engine, a, b):
    assert engine.contradictory(_leg(a), _leg(b))
    assert engine.contradictory(_leg(b), _leg(a))


def test_team_total_same_side_contradicts(engine):
    assert engine.contradictory(_leg("TTO", "home"), _leg("TTU", "home"))


def test_team_total_different_side_is_fine(engine):
    # Over on one team, under on the other team is a legitimate combo.
    assert not engine.contradictory(_leg("TTO", "home"), _leg("TTU", "away"))


def test_unrelated_types_do_not_contradict(engine):
    assert not engine.contradictory(_leg("ML"), _leg("HR"))
    assert not engine.contradictory(_leg("NRFI"), _leg("GTU"))


def test_contra_table_has_no_self_pairs(engine):
    # A type can never contradict itself in the table.
    assert all(a != b for a, b in engine._CONTRA)
