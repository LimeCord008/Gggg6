"""validate_and_place — the rules enforced in-process and *never* trusted to Claude.

This is the money-critical gate: family/pool separation, per-game leg caps,
contradiction filtering, leg-count bounds and the combined-odds window.
"""

import csv

import pytest


def cand(cid, ctype, game_pk, odds, p=0.5, **extra):
    base = {"id": cid, "type": ctype, "game_pk": game_pk, "odds": odds,
            "p": p, "pick": f"{ctype} pick", "game": f"game {game_pk}"}
    base.update(extra)
    return base


def by_id(*cands):
    return {c["id"]: c for c in cands}


def proposal(name, *leg_ids, rationale="r"):
    return {"name": name, "leg_ids": list(leg_ids), "rationale": rationale}


def _log_rows(engine):
    with open(engine.LOG_FILE, newline="") as f:
        return list(csv.reader(f))


# --- the headline guarantee: no moneyline ever survives into TOTALS ---------

def test_main_leg_is_rejected_from_totals_family(engine):
    legs = by_id(
        cand("GTO1", "GTO", 1, 2.6, line=8.5, lam=9.0),
        cand("NR2", "NRFI", 2, 2.5, lam=0.4),
        cand("YR3", "YRFI", 3, 2.7, lam=2.0),
        cand("ML9", "ML", 1, 1.9),            # smuggled-in moneyline
    )
    tickets = []
    placed = engine.validate_and_place(
        [proposal("sneaky", "GTO1", "NR2", "YR3", "ML9")],
        legs, tickets, "TOTALS", 3, (10.0, 330.0), (3, 10))

    assert placed == 1
    types = {L["type"] for L in tickets[0]["legs"]}
    assert "ML" not in types
    assert types <= engine.TOTALS_TYPES
    assert any(row[1] == "REJECT_LEG" for row in _log_rows(engine))


def test_totals_leg_is_rejected_from_main_family(engine):
    legs = by_id(
        cand("ML1", "ML", 1, 6.0),
        cand("HR2", "HR", 2, 7.0, player_id=99),
        cand("K3", "K", 3, 1.5, line=5.5),
        cand("GTO9", "GTO", 1, 2.0, line=8.5),  # totals leg has no place in MAIN
    )
    tickets = []
    engine.validate_and_place(
        [proposal("mix", "ML1", "HR2", "K3", "GTO9")],
        legs, tickets, "MAIN", 3, (10.0, 330.0), (3, 10))

    types = {L["type"] for L in tickets[0]["legs"]}
    assert types <= engine.MAIN_TYPES


# --- per-game leg cap --------------------------------------------------------

def test_max_legs_per_game_enforced(engine):
    legs = by_id(
        cand("A", "HR", 7, 4.0, player_id=1),
        cand("B", "HR", 7, 4.0, player_id=2),
        cand("C", "HR", 7, 4.0, player_id=3),  # third leg, same game -> dropped
    )
    tickets = []
    engine.validate_and_place(
        [proposal("stack", "A", "B", "C")],
        legs, tickets, "MAIN", 3, (10.0, 330.0), (1, 10))

    assert len(tickets[0]["legs"]) == engine.MAX_LEGS_PER_GAME


# --- contradiction filtering -------------------------------------------------

def test_contradictory_leg_dropped(engine):
    legs = by_id(
        cand("O", "GTO", 5, 6.0, line=8.5),
        cand("U", "GTU", 5, 6.0, line=8.5),  # contradicts O
        cand("N", "NRFI", 6, 4.0, lam=0.4),
    )
    tickets = []
    engine.validate_and_place(
        [proposal("conflict", "O", "U", "N")],
        legs, tickets, "TOTALS", 3, (10.0, 330.0), (2, 10))

    leg_ids = {L["id"] for L in tickets[0]["legs"]}
    assert not ({"O", "U"} <= leg_ids)  # never both
    assert "N" in leg_ids


# --- window + leg-count stand-downs ------------------------------------------

def test_below_window_stands_down(engine):
    legs = by_id(
        cand("A", "ML", 1, 1.2),
        cand("B", "ML", 2, 1.2),
        cand("C", "ML", 3, 1.2),  # product ~1.7, far below the 10x floor
    )
    tickets = []
    placed = engine.validate_and_place(
        [proposal("weak", "A", "B", "C")],
        legs, tickets, "MAIN", 3, (10.0, 330.0), (3, 10))

    assert placed == 0
    assert tickets == []
    assert any(row[1] == "STAND_DOWN" for row in _log_rows(engine))


def test_above_window_stands_down(engine):
    legs = by_id(
        cand("A", "HR", 1, 20.0),
        cand("B", "HR", 2, 20.0),  # product 400 > 330 ceiling
    )
    tickets = []
    placed = engine.validate_and_place(
        [proposal("moon", "A", "B")],
        legs, tickets, "MAIN", 3, (10.0, 330.0), (1, 10))

    assert placed == 0


def test_too_few_legs_stands_down(engine):
    legs = by_id(cand("A", "ML", 1, 50.0))
    tickets = []
    placed = engine.validate_and_place(
        [proposal("lonely", "A")],
        legs, tickets, "MAIN", 3, (10.0, 330.0), (3, 10))
    assert placed == 0


# --- ticket cap + happy path -------------------------------------------------

def test_ticket_cap_truncates_proposals(engine):
    legs = by_id(
        cand("A", "HR", 1, 5.0), cand("B", "HR", 2, 5.0),
        cand("C", "HR", 3, 5.0), cand("D", "HR", 4, 5.0),
    )
    proposals = [
        proposal("t1", "A", "B"), proposal("t2", "C", "D"),
        proposal("t3", "A", "C"),  # beyond cap=2, never considered
    ]
    tickets = []
    placed = engine.validate_and_place(
        proposals, legs, tickets, "MAIN", 2, (10.0, 330.0), (2, 10))
    assert placed == 2


def test_happy_path_fields(engine):
    legs = by_id(
        cand("ML1", "ML", 1, 1.9),
        cand("HR2", "HR", 2, 7.0, player_id=42),
        cand("HR3", "HR", 3, 4.0, player_id=43),
    )
    tickets = []
    placed = engine.validate_and_place(
        [proposal("ladder", "ML1", "HR2", "HR3")],
        legs, tickets, "MAIN", 3, (10.0, 330.0), (3, 10))

    assert placed == 1
    t = tickets[0]
    assert t["family"] == "MAIN"
    assert t["stake"] == engine.STAKE
    assert t["combined"] == pytest.approx(round(1.9 * 7.0 * 4.0, 1))
    assert t["potential"] == pytest.approx(round(engine.STAKE * t["combined"], 2))
    assert t["status"] == "OPEN"
    assert all(L["status"] == "PENDING" for L in t["legs"])
    # optional leg fields are carried through when present
    assert any("player_id" in L for L in t["legs"])
