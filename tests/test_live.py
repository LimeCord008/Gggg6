import parlay_engine.live as live
from parlay_engine import bankroll
from parlay_engine.live import ticket_value
from parlay_engine.sports import get_adapter

from conftest import make_game, make_leg, make_ticket

MLB = get_adapter("mlb")


def settle(L, game, box=None):
    return MLB.settle_leg(L, game, box if box is not None else {})


def test_settle_ml():
    g = make_game(th=5, ta=3)
    L = make_leg("ML", pick="Boston Red Sox ML")
    assert settle(L, g) and L["status"] == "WON"
    L = make_leg("ML", pick="New York Yankees ML")
    assert settle(L, g) and L["status"] == "LOST"
    L = make_leg("ML", pick="Boston Red Sox ML")
    assert not settle(L, make_game(state="Live", inning=7))
    assert L["status"] == "PENDING"


def test_settle_first_inning_types():
    quiet = make_game(state="Live", inning=3, first_home=0, first_away=0)
    loud = make_game(state="Live", inning=3, first_home=1, first_away=1)
    for type_, game, want in (("NRFI", quiet, "WON"), ("NRFI", loud, "LOST"),
                              ("YRFI", loud, "WON"), ("YRFI", quiet, "LOST")):
        L = make_leg(type_)
        assert settle(L, game) and L["status"] == want
    L = make_leg("F1O", line=1.5)
    assert settle(L, loud) and L["status"] == "WON"
    L = make_leg("F1U", line=1.5)
    assert settle(L, loud) and L["status"] == "LOST"
    L = make_leg("NRFI")
    assert not settle(L, make_game(state="Live", inning=1))


def test_settle_game_totals():
    L = make_leg("GTO", line=7.5)          # over clinches once the total clears
    assert settle(L, make_game(state="Live", th=5, ta=3, inning=6))
    assert L["status"] == "WON"
    L = make_leg("GTU", line=7.5)          # same situation kills the under
    assert settle(L, make_game(state="Live", th=5, ta=3, inning=6))
    assert L["status"] == "LOST"
    L = make_leg("GTU", line=8.5)
    assert settle(L, make_game(th=5, ta=3)) and L["status"] == "WON"
    L = make_leg("GTU", line=8.5)          # live and under the line: still open
    assert not settle(L, make_game(state="Live", th=3, ta=2, inning=5))


def test_settle_team_totals():
    g = make_game(th=6, ta=1)
    L = make_leg("TTO", line=4.5, side="home")
    assert settle(L, g) and L["status"] == "WON"
    L = make_leg("TTU", line=1.5, side="away")
    assert settle(L, g) and L["status"] == "WON"
    L = make_leg("TTO", line=4.5, side="away")
    assert settle(L, g) and L["status"] == "LOST"


def _fake_box(stats):
    return {"teams": {"home": {"players": {"ID99": {"stats": stats}}},
                      "away": {"players": {}}}}


def _patch_box(monkeypatch, stats):
    monkeypatch.setattr(MLB, "boxscore", lambda pk: _fake_box(stats))


def test_settle_props(monkeypatch):
    _patch_box(monkeypatch, {"batting": {"homeRuns": 1}})
    L = make_leg("HR", player_id=99)
    assert settle(L, make_game(state="Live", inning=4)) and L["status"] == "WON"

    _patch_box(monkeypatch, {"batting": {"homeRuns": 0}})
    L = make_leg("HR", player_id=99)
    assert settle(L, make_game(state="Final")) and L["status"] == "LOST"

    _patch_box(monkeypatch, {"pitching": {"strikeOuts": 7}})
    L = make_leg("K", player_id=99, line=5.5)
    assert settle(L, make_game(state="Live", inning=6)) and L["status"] == "WON"

    _patch_box(monkeypatch, {"pitching": {"strikeOuts": 4}})
    L = make_leg("K", player_id=99, line=5.5)
    assert settle(L, make_game(state="Final")) and L["status"] == "LOST"


def test_prop_leg_with_no_boxscore_stays_pending(monkeypatch):
    monkeypatch.setattr(MLB, "boxscore", lambda pk: _fake_box({}))
    L = make_leg("HR", player_id=12345)          # not in the box
    assert not settle(L, make_game(state="Live", inning=4))
    assert L["status"] == "PENDING"


def test_update_leg_live_probability():
    L = make_leg("ML", pick="Boston Red Sox ML")
    MLB.update_leg(L, make_game(state="Live", th=4, ta=2, inning=6), {})
    assert L["status"] == "PENDING"
    assert L["p_now"] == 0.5 + 2 * 0.08 * (1 + 6 / 9)

    L = make_leg("GTU", line=9.5, lam=9.0)
    MLB.update_leg(L, make_game(state="Live", th=3, ta=2, inning=6), {})
    assert L["status"] == "PENDING" and 0 < L["p_now"] < 1


def test_live_total_prob_tightens_as_the_game_ends():
    """With 4 runs in and a 9.5 line, the under gets likelier as time runs out."""
    early, late = make_leg("GTU", line=9.5, lam=9.0), make_leg("GTU", line=9.5, lam=9.0)
    MLB.update_leg(early, make_game(state="Live", th=2, ta=2, inning=3), {})
    MLB.update_leg(late, make_game(state="Live", th=2, ta=2, inning=8), {})
    assert late["p_now"] > early["p_now"]


def test_ticket_value():
    won = make_leg("ML", odds=3.0, status="WON")
    pend = make_leg("NRFI", pk=2, odds=2.0, p=0.6)
    assert ticket_value(make_ticket([won, pend])) == round(
        0.25 * 3.0 * 0.6 * 2.0, 2)
    pend2 = {**pend, "p_now": 0.9}
    assert ticket_value(make_ticket([won, pend2])) == round(
        0.25 * 3.0 * 0.9 * 2.0, 2)
    lost = make_leg("ML", odds=3.0, status="LOST")
    assert ticket_value(make_ticket([lost, pend])) == 0.0


def _tick(monkeypatch, ticket):
    monkeypatch.setattr(live, "enabled_adapters", lambda: [])
    tickets = [ticket]
    live.monitor_tick(tickets, {"crunch": {}})
    return ticket


def test_monitor_cashout_at_4x(monkeypatch):
    t = make_ticket([make_leg("ML", odds=8.0, status="WON"),
                     make_leg("NRFI", pk=2, odds=1.2, p=0.8, p_now=0.8)])
    t = _tick(monkeypatch, t)
    # value 0.25*8*0.96 = 1.92 >= 4x stake -> rug pull at the 7% haircut
    assert t["status"] == "CASHED"
    assert t["cashed"] == round(1.92 * 0.93, 2)


def test_monitor_trailing_stop(monkeypatch):
    t = make_ticket([make_leg("ML", odds=8.0, status="WON"),
                     make_leg("NRFI", pk=2, odds=1.2, p=0.8, p_now=0.36)])
    t["peak"] = 1.25    # armed (>= 2x stake); value 0.86 <= 0.875 trail level
    t = _tick(monkeypatch, t)
    assert t["status"] == "CASHED"


def test_monitor_dead_and_full_hit(monkeypatch):
    dead = _tick(monkeypatch, make_ticket(
        [make_leg("ML", status="LOST"), make_leg("NRFI", pk=2, status="WON")]))
    assert dead["status"] == "DEAD" and dead["value"] == 0.0

    hit = _tick(monkeypatch, make_ticket(
        [make_leg("ML", odds=4.0, status="WON"),
         make_leg("NRFI", pk=2, odds=3.0, status="WON")]))
    assert hit["status"] == "WON_FULL" and hit["value"] == hit["potential"]


def test_settlement_credits_the_bankroll(monkeypatch):
    start = bankroll.balance()
    hit = _tick(monkeypatch, make_ticket(
        [make_leg("ML", odds=4.0, status="WON"),
         make_leg("NRFI", pk=2, odds=3.0, status="WON")]))
    assert bankroll.balance() == round(start + hit["potential"], 2)


def test_unknown_sport_on_a_ticket_is_skipped(monkeypatch):
    monkeypatch.setattr(live, "enabled_adapters", lambda: [])
    t = make_ticket([make_leg("ML", status="LOST")], sport="cricket")
    live.monitor_tick([t], {"crunch": {}})
    assert t["status"] == "OPEN"          # left alone rather than crashing
