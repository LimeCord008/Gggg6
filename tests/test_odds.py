import pytest

import parlay_engine.odds as odds
from parlay_engine.config import MIN_EDGE
from parlay_engine.odds import (_median_prices, apply_edge_gate,
                                price_candidates)
from parlay_engine.sports import get_adapter
from parlay_engine.utils import devig_pair, p_over_pmf, pmf_vector

MLB = get_adapter("mlb")
NBA = get_adapter("nba")


def event(home="Boston Red Sox", away="New York Yankees", point=8.5):
    def book(h, a, over, under):
        return {"markets": [
            {"key": "h2h", "outcomes": [{"name": home, "price": h},
                                        {"name": away, "price": a}]},
            {"key": "totals", "outcomes": [
                {"name": "Over", "point": point, "price": over},
                {"name": "Under", "point": point, "price": under}]}]}
    return {"home_team": home, "away_team": away,
            "bookmakers": [book(1.80, 2.10, 1.95, 1.87),
                           book(1.90, 2.00, 1.91, 1.91),
                           book(1.85, 2.05, 1.99, 1.83)]}


META = {1: {"home": "Boston Red Sox", "away": "New York Yankees"}}


def ml_cand(p=0.58):
    return {"id": "ML1", "type": "ML", "game_pk": 1, "pick": "Boston Red Sox ML",
            "game": "NYY @ BOS", "p": p, "odds": 1.64, "odds_src": "model",
            "why": "starter edge"}


def gto_cand(lam=9.2):
    return {"id": "GTO1", "type": "GTO", "game_pk": 1, "pick": "Over 9.5 runs",
            "game": "NYY @ BOS", "p": 0.6, "odds": 1.59, "odds_src": "model",
            "line": 9.5, "lam": lam, "why": "λ=9.2"}


def test_median_prices_and_devig():
    prices, _ = _median_prices(event(), "h2h")
    assert prices["Boston Red Sox"] == 1.85          # median of 1.80/1.90/1.85
    prices, line = _median_prices(event(), "totals")
    assert line == 8.5 and prices[("Over", 8.5)] == 1.95
    assert devig_pair(1.85, 2.05) == pytest.approx(2.05 / (1.85 + 2.05))


def test_ml_priced_from_book(monkeypatch):
    monkeypatch.setattr(odds, "fetch_book_events", lambda k: [event()])
    c = ml_cand()
    assert price_candidates([c], [], META, MLB) == 1
    assert c["odds"] == 1.85 and c["odds_src"] == "book"
    assert c["edge"] == round(0.58 - devig_pair(1.85, 2.05), 3)
    assert "book" in c["why"]


def test_game_total_repriced_at_book_line(monkeypatch):
    monkeypatch.setattr(odds, "fetch_book_events", lambda k: [event()])
    c = gto_cand()
    assert price_candidates([], [c], META, MLB) == 1
    assert c["line"] == 8.5 and c["odds"] == 1.95 and c["odds_src"] == "book"
    # the model is re-asked at the book's line, using the NB distribution
    assert c["p"] == round(p_over_pmf(8.5, pmf_vector(9.2)), 3)
    assert c["pick"] == "Over 8.5 runs"


def test_totals_use_the_sports_own_unit_and_distribution(monkeypatch):
    monkeypatch.setattr(odds, "fetch_book_events",
                        lambda k: [event(home="Boston Celtics",
                                         away="Miami Heat", point=215.5)])
    meta = {1: {"home": "Boston Celtics", "away": "Miami Heat"}}
    c = {"id": "GTO1", "type": "GTO", "game_pk": 1, "pick": "Over 214.5 points",
         "game": "MIA @ BOS", "p": 0.6, "odds": 1.6, "odds_src": "model",
         "line": 214.5, "lam": 218.0, "sigma": 12.0, "why": "proj"}
    assert price_candidates([], [c], meta, NBA) == 1
    assert c["pick"] == "Over 215.5 points"          # normal model, points unit
    assert 0.0 < c["p"] < 1.0


def test_unmatched_game_keeps_model_odds(monkeypatch):
    monkeypatch.setattr(odds, "fetch_book_events",
                        lambda k: [event(home="Chicago Cubs",
                                         away="Miami Marlins")])
    c = ml_cand()
    assert price_candidates([c], [], META, MLB) == 0
    assert c["odds"] == 1.64 and c["odds_src"] == "model"


def test_no_key_graceful_fallback(monkeypatch):
    monkeypatch.setattr(odds, "fetch_book_events", lambda k: None)
    c = ml_cand()
    assert price_candidates([c], [], META, MLB) == 0
    assert c["odds"] == 1.64 and c["odds_src"] == "model"


def test_fetch_requires_key(monkeypatch):
    monkeypatch.delenv("ODDS_API_KEY", raising=False)
    assert odds.fetch_book_events("baseball_mlb") is None


# --------------------------------------------------------------------
# The edge gate
# --------------------------------------------------------------------

def test_edge_gate_drops_priced_legs_without_edge():
    """A 60% shot at a 60% price is not a bet."""
    keep = {"id": "a", "odds_src": "book", "edge": MIN_EDGE + 0.01}
    drop = {"id": "b", "odds_src": "book", "edge": 0.0}
    negative = {"id": "c", "odds_src": "book", "edge": -0.05}
    kept = apply_edge_gate([keep, drop, negative])
    assert [c["id"] for c in kept] == ["a"]


def test_edge_gate_leaves_model_priced_legs_alone():
    """No book price means no edge to measure — the p threshold already applied."""
    model_leg = {"id": "m", "odds_src": "model", "p": 0.62}
    assert apply_edge_gate([model_leg]) == [model_leg]


def test_edge_gate_boundary_is_inclusive():
    at_threshold = {"id": "a", "odds_src": "book", "edge": MIN_EDGE}
    assert apply_edge_gate([at_threshold]) == [at_threshold]
