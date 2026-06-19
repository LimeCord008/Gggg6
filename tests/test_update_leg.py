"""Bet settlement: update_leg across all eight leg types, plus ticket_value."""

import pytest


def game(state="Live", inning=5, home_runs=0, away_runs=0, first=None,
         home_name="Giants", away_name="Padres", pk=201):
    """Minimal statsapi-shaped game dict. `first` = (home, away) 1st-inning runs."""
    innings = []
    if first is not None:
        innings = [{"home": {"runs": first[0]}, "away": {"runs": first[1]}}]
    return {
        "gamePk": pk,
        "status": {"abstractGameState": state},
        "teams": {"home": {"team": {"name": home_name}},
                  "away": {"team": {"name": away_name}}},
        "linescore": {"currentInning": inning,
                      "teams": {"home": {"runs": home_runs},
                                "away": {"runs": away_runs}},
                      "innings": innings},
    }


# --- moneyline ---------------------------------------------------------------

def test_ml_final_win_and_loss(engine):
    leg = {"type": "ML", "pick": "Giants ML"}
    engine.update_leg(leg, game(state="Final", home_runs=5, away_runs=3), {})
    assert leg["status"] == "WON"

    leg = {"type": "ML", "pick": "Giants ML"}
    engine.update_leg(leg, game(state="Final", home_runs=2, away_runs=6), {})
    assert leg["status"] == "LOST"


def test_ml_live_sets_p_now(engine):
    # A live (unfinished) ML leg gets a refreshed p_now but is NOT settled yet.
    leg = {"type": "ML", "pick": "Giants ML", "p": 0.5}
    engine.update_leg(leg, game(state="Live", inning=7, home_runs=4, away_runs=2), {})
    assert "p_now" in leg
    assert "status" not in leg
    assert leg["p_now"] > 0.5  # leading team's live win prob rises above 0.5


# --- first-inning run lines --------------------------------------------------

def test_nrfi_and_yrfi_settle(engine):
    scoreless = game(state="Live", inning=3, first=(0, 0))
    nrfi = {"type": "NRFI"}
    yrfi = {"type": "YRFI"}
    engine.update_leg(nrfi, scoreless, {})
    engine.update_leg(yrfi, scoreless, {})
    assert nrfi["status"] == "WON"
    assert yrfi["status"] == "LOST"

    scored = game(state="Live", inning=3, first=(1, 0))
    nrfi, yrfi = {"type": "NRFI"}, {"type": "YRFI"}
    engine.update_leg(nrfi, scored, {})
    engine.update_leg(yrfi, scored, {})
    assert nrfi["status"] == "LOST"
    assert yrfi["status"] == "WON"


def test_first_inning_not_settled_until_complete(engine):
    # inning 1 still in progress -> no settlement
    leg = {"type": "NRFI"}
    engine.update_leg(leg, game(state="Live", inning=1, first=(0, 0)), {})
    assert "status" not in leg


def test_f1_over_under(engine):
    two_runs = game(state="Live", inning=3, first=(1, 1))
    o = {"type": "F1O", "line": 1.5}
    u = {"type": "F1U", "line": 1.5}
    engine.update_leg(o, two_runs, {})
    engine.update_leg(u, two_runs, {})
    assert o["status"] == "WON"
    assert u["status"] == "LOST"


# --- game totals -------------------------------------------------------------

def test_gto_wins_midgame_once_total_clears_line(engine):
    leg = {"type": "GTO", "line": 8.5, "lam": 9.0}
    engine.update_leg(leg, game(state="Live", inning=6, home_runs=5, away_runs=4), {})
    assert leg["status"] == "WON"


def test_gtu_loses_midgame_once_total_clears_line(engine):
    leg = {"type": "GTU", "line": 8.5, "lam": 9.0}
    engine.update_leg(leg, game(state="Live", inning=6, home_runs=5, away_runs=4), {})
    assert leg["status"] == "LOST"


def test_gtu_wins_at_final_under_line(engine):
    leg = {"type": "GTU", "line": 8.5, "lam": 9.0}
    engine.update_leg(leg, game(state="Final", home_runs=3, away_runs=4), {})
    assert leg["status"] == "WON"


def test_gto_live_sets_p_now(engine):
    leg = {"type": "GTO", "line": 8.5, "lam": 9.0}
    engine.update_leg(leg, game(state="Live", inning=4, home_runs=2, away_runs=2), {})
    assert "p_now" in leg and leg.get("status") != "WON"


# --- team totals -------------------------------------------------------------

def test_tto_home_wins_midgame(engine):
    leg = {"type": "TTO", "line": 3.5, "lam": 4.0, "side": "home"}
    engine.update_leg(leg, game(state="Live", inning=6, home_runs=4, away_runs=0), {})
    assert leg["status"] == "WON"


def test_ttu_away_wins_at_final(engine):
    leg = {"type": "TTU", "line": 3.5, "lam": 4.0, "side": "away"}
    engine.update_leg(leg, game(state="Final", home_runs=6, away_runs=2), {})
    assert leg["status"] == "WON"


# --- HR / K via boxscore (box_cache pre-populated => no network) -------------

def _box(pk, player_id, side, batting=None, pitching=None):
    stats = {}
    if batting is not None:
        stats["batting"] = batting
    if pitching is not None:
        stats["pitching"] = pitching
    return {pk: {"teams": {
        "home": {"players": {}}, "away": {"players": {}},
        side: {"players": {f"ID{player_id}": {"stats": stats}}}}}}


def test_hr_leg_wins_when_player_homers(engine):
    leg = {"type": "HR", "player_id": 6001, "p": 0.2}
    g = game(state="Live", inning=5, pk=201)
    cache = _box(201, 6001, "home", batting={"homeRuns": 1})
    engine.update_leg(leg, g, cache)
    assert leg["status"] == "WON"


def test_hr_leg_loses_at_final_with_no_homer(engine):
    leg = {"type": "HR", "player_id": 6001, "p": 0.2}
    g = game(state="Final", inning=9, pk=201)
    cache = _box(201, 6001, "home", batting={"homeRuns": 0})
    engine.update_leg(leg, g, cache)
    assert leg["status"] == "LOST"


def test_k_leg_wins_when_strikeouts_exceed_line(engine):
    leg = {"type": "K", "player_id": 5003, "line": 5.5, "p": 0.62}
    g = game(state="Live", inning=6, pk=201)
    cache = _box(201, 5003, "home", pitching={"strikeOuts": 7})
    engine.update_leg(leg, g, cache)
    assert leg["status"] == "WON"


# --- ticket_value ------------------------------------------------------------

def test_ticket_value_zero_if_any_leg_lost(engine):
    t = {"stake": 0.10, "legs": [
        {"status": "WON", "odds": 5.0, "p": 0.2},
        {"status": "LOST", "odds": 3.0, "p": 0.3}]}
    assert engine.ticket_value(t) == 0.0


def test_ticket_value_multiplies_won_legs_at_full_odds(engine):
    t = {"stake": 0.10, "legs": [
        {"status": "WON", "odds": 5.0, "p": 0.2},
        {"status": "WON", "odds": 4.0, "p": 0.25}]}
    assert engine.ticket_value(t) == pytest.approx(0.10 * 5.0 * 4.0)


def test_ticket_value_uses_p_now_for_pending(engine):
    t = {"stake": 0.10, "legs": [
        {"status": "PENDING", "odds": 5.0, "p": 0.2, "p_now": 0.3}]}
    assert engine.ticket_value(t) == pytest.approx(round(0.10 * 0.3 * 5.0, 2))
