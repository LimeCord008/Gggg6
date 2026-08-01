import parlay_engine.live as live
from parlay_engine.live import settle_leg, ticket_value, update_leg

from conftest import make_game, make_leg, make_ticket


def test_settle_ml():
    g = make_game(th=5, ta=3)
    L = make_leg("ML", pick="Boston Red Sox ML")
    assert settle_leg(L, g, {}) and L["status"] == "WON"
    L = make_leg("ML", pick="New York Yankees ML")
    assert settle_leg(L, g, {}) and L["status"] == "LOST"
    # live game never settles a moneyline
    L = make_leg("ML", pick="Boston Red Sox ML")
    assert not settle_leg(L, make_game(state="Live", inning=7), {})
    assert L["status"] == "PENDING"


def test_settle_first_inning_types():
    quiet = make_game(state="Live", inning=3, first_home=0, first_away=0)
    loud = make_game(state="Live", inning=3, first_home=1, first_away=1)
    for type_, game, want in (("NRFI", quiet, "WON"), ("NRFI", loud, "LOST"),
                              ("YRFI", loud, "WON"), ("YRFI", quiet, "LOST")):
        L = make_leg(type_)
        assert settle_leg(L, game, {}) and L["status"] == want
    L = make_leg("F1O", line=1.5)
    assert settle_leg(L, loud, {}) and L["status"] == "WON"
    L = make_leg("F1U", line=1.5)
    assert settle_leg(L, loud, {}) and L["status"] == "LOST"
    # first inning still in progress -> nothing settles
    L = make_leg("NRFI")
    assert not settle_leg(L, make_game(state="Live", inning=1), {})


def test_settle_game_totals():
    L = make_leg("GTO", line=7.5)          # early win once total clears the line
    assert settle_leg(L, make_game(state="Live", th=5, ta=3, inning=6), {})
    assert L["status"] == "WON"
    L = make_leg("GTU", line=7.5)          # same situation kills the under
    assert settle_leg(L, make_game(state="Live", th=5, ta=3, inning=6), {})
    assert L["status"] == "LOST"
    L = make_leg("GTU", line=8.5)
    assert settle_leg(L, make_game(th=5, ta=3), {}) and L["status"] == "WON"
    L = make_leg("GTU", line=8.5)          # live and under the line: still open
    assert not settle_leg(L, make_game(state="Live", th=3, ta=2, inning=5), {})


def test_settle_team_totals():
    g = make_game(th=6, ta=1)
    L = make_leg("TTO", line=4.5, side="home")
    assert settle_leg(L, g, {}) and L["status"] == "WON"
    L = make_leg("TTU", line=1.5, side="away")
    assert settle_leg(L, g, {}) and L["status"] == "WON"
    L = make_leg("TTO", line=4.5, side="away")
    assert settle_leg(L, g, {}) and L["status"] == "LOST"


def _fake_box(stats):
    return {"teams": {"home": {"players": {"ID99": {"stats": stats}}},
                      "away": {"players": {}}}}


def test_settle_props(monkeypatch):
    monkeypatch.setattr(live, "boxscore",
                        lambda pk: _fake_box({"batting": {"homeRuns": 1}}))
    L = make_leg("HR", player_id=99)
    assert settle_leg(L, make_game(state="Live", inning=4), {})
    assert L["status"] == "WON"
    monkeypatch.setattr(live, "boxscore",
                        lambda pk: _fake_box({"batting": {"homeRuns": 0}}))
    L = make_leg("HR", player_id=99)
    assert settle_leg(L, make_game(state="Final"), {}) and L["status"] == "LOST"
    monkeypatch.setattr(live, "boxscore",
                        lambda pk: _fake_box({"pitching": {"strikeOuts": 7}}))
    L = make_leg("K", player_id=99, line=5.5)
    assert settle_leg(L, make_game(state="Live", inning=6), {})
    assert L["status"] == "WON"
    monkeypatch.setattr(live, "boxscore",
                        lambda pk: _fake_box({"pitching": {"strikeOuts": 4}}))
    L = make_leg("K", player_id=99, line=5.5)
    assert settle_leg(L, make_game(state="Final"), {}) and L["status"] == "LOST"


def test_update_leg_live_probability():
    L = make_leg("ML", pick="Boston Red Sox ML")
    update_leg(L, make_game(state="Live", th=4, ta=2, inning=6), {})
    assert L["status"] == "PENDING"
    assert L["p_now"] == 0.5 + 2 * 0.08 * (1 + 6 / 9)
    L = make_leg("GTU", line=9.5, lam=9.0)
    update_leg(L, make_game(state="Live", th=3, ta=2, inning=6), {})
    assert L["status"] == "PENDING" and 0 < L["p_now"] < 1


def test_ticket_value():
    won = make_leg("ML", odds=3.0, status="WON")
    pend = make_leg("NRFI", pk=2, odds=2.0, p=0.6)
    assert ticket_value(make_ticket([won, pend])) == round(0.1 * 3.0 * 0.6 * 2.0, 2)
    pend2 = {**pend, "p_now": 0.9}
    assert ticket_value(make_ticket([won, pend2])) == round(0.1 * 3.0 * 0.9 * 2.0, 2)
    lost = make_leg("ML", odds=3.0, status="LOST")
    assert ticket_value(make_ticket([lost, pend])) == 0.0


def _tick(monkeypatch, ticket):
    monkeypatch.setattr(live, "schedule_today", lambda: [])
    tickets = [ticket]
    state = {"crunch_date": "", "crunch_count": 0}
    live.monitor_tick(tickets, state)
    return ticket


def test_monitor_cashout_at_4x(monkeypatch):
    t = make_ticket([make_leg("ML", odds=8.0, status="WON"),
                     make_leg("NRFI", pk=2, odds=1.2, p=0.8, p_now=0.8)])
    t = _tick(monkeypatch, t)
    # value 0.1*8*0.96 = 0.77 >= 4x stake -> rug pull at the 7% haircut
    assert t["status"] == "CASHED"
    assert t["cashed"] == round(0.77 * 0.93, 2)


def test_monitor_trailing_stop(monkeypatch):
    t = make_ticket([make_leg("ML", odds=8.0, status="WON"),
                     make_leg("NRFI", pk=2, odds=1.2, p=0.8, p_now=0.36)])
    t["peak"] = 0.50    # armed (>= 2x stake); value 0.346 <= 0.35 trail level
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
