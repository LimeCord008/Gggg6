import pytest

import parlay_engine.odds as odds
from parlay_engine.odds import _devig_pair, _median_prices, price_candidates
from parlay_engine.utils import p_over


def event(home="Boston Red Sox", away="New York Yankees"):
    def book(h, a, over, under, point=8.5):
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


def ml_cand():
    return {"id": "ML1", "type": "ML", "game_pk": 1, "pick": "Boston Red Sox ML",
            "game": "NYY @ BOS", "p": 0.58, "odds": 1.64, "odds_src": "model",
            "why": "starter edge"}


def gto_cand():
    return {"id": "GTO1", "type": "GTO", "game_pk": 1, "pick": "Over 9.5 runs",
            "game": "NYY @ BOS", "p": 0.6, "odds": 1.59, "odds_src": "model",
            "line": 9.5, "lam": 9.2, "why": "λ=9.2"}


def test_median_prices_and_devig():
    prices, _ = _median_prices(event(), "h2h")
    assert prices["Boston Red Sox"] == 1.85          # median of 1.80/1.90/1.85
    prices, line = _median_prices(event(), "totals")
    assert line == 8.5 and prices[("Over", 8.5)] == 1.95
    p = _devig_pair(1.85, 2.05)
    assert p == pytest.approx(2.05 / (1.85 + 2.05))
    assert _devig_pair(2.0, 2.0) == pytest.approx(0.5)


def test_ml_priced_from_book(monkeypatch):
    monkeypatch.setattr(odds, "fetch_book_events", lambda: [event()])
    c = ml_cand()
    assert price_candidates([c], [], META) == 1
    assert c["odds"] == 1.85 and c["odds_src"] == "book"
    assert c["edge"] == round(0.58 - _devig_pair(1.85, 2.05), 3)
    assert "book" in c["why"]


def test_game_total_repriced_at_book_line(monkeypatch):
    monkeypatch.setattr(odds, "fetch_book_events", lambda: [event()])
    c = gto_cand()
    assert price_candidates([], [c], META) == 1
    assert c["line"] == 8.5 and c["odds"] == 1.95 and c["odds_src"] == "book"
    assert c["p"] == round(p_over(8.5, 9.2), 3)      # model repriced at book line
    assert c["pick"] == "Over 8.5 runs"


def test_unmatched_game_keeps_model_odds(monkeypatch):
    monkeypatch.setattr(odds, "fetch_book_events",
                        lambda: [event(home="Chicago Cubs", away="Miami Marlins")])
    c = ml_cand()
    assert price_candidates([c], [], META) == 0
    assert c["odds"] == 1.64 and c["odds_src"] == "model"


def test_no_key_graceful_fallback(monkeypatch):
    monkeypatch.setattr(odds, "fetch_book_events", lambda: None)
    c = ml_cand()
    assert price_candidates([c], [], META) == 0
    assert c["odds"] == 1.64 and c["odds_src"] == "model"


def test_fetch_requires_key(monkeypatch):
    monkeypatch.delenv("ODDS_API_KEY", raising=False)
    assert odds.fetch_book_events() is None
