import parlay_engine.grader as grader
from parlay_engine.grader import (build_report, calibration_buckets,
                                  edge_buckets, settle_tickets)
from parlay_engine.sports import get_adapter

from conftest import make_game, make_leg, make_ticket, nhl_game

MLB = get_adapter("mlb")
NHL = get_adapter("nhl")


def test_build_report_family_math():
    hit = make_ticket([make_leg("ML", status="WON"),
                       make_leg("K", pk=2, status="WON")],
                      status="WON_FULL", combined=12.0)
    hit["value"] = hit["potential"]                      # 3.00 on 0.25
    dead = make_ticket([make_leg("NRFI", status="LOST")],
                       family="TOTALS", status="DEAD")
    dead["value"] = 0.0
    cashed = make_ticket([make_leg("ML", status="WON"),
                          make_leg("HR", pk=2, p=0.2, status="LOST")],
                         status="CASHED", combined=20.0, cashed=0.90)
    rep = build_report([hit, dead, cashed])

    main = rep["families"]["MAIN"]
    assert main["tickets"] == 2 and main["full_hits"] == 1 and main["rug_pulls"] == 1
    assert main["staked"] == 0.5 and main["returned"] == 3.9
    assert main["pnl"] == 3.4 and main["roi"] == round(3.4 / 0.5, 3)
    tot = rep["families"]["TOTALS"]
    assert tot["dead"] == 1 and tot["returned"] == 0.0 and tot["pnl"] == -0.25

    assert rep["leg_types"]["ML"] == {"n": 2, "wins": 2, "hit_rate": 1.0,
                                      "predicted_p": 0.6}
    assert rep["leg_types"]["NRFI"]["hit_rate"] == 0.0


def test_report_splits_by_sport():
    mlb_t = make_ticket([make_leg("ML", status="WON")], status="WON_FULL",
                        combined=10.0, sport="mlb")
    mlb_t["value"] = mlb_t["potential"]
    nhl_t = make_ticket([make_leg("ML", status="LOST")], status="DEAD",
                        sport="nhl")
    nhl_t["value"] = 0.0
    rep = build_report([mlb_t, nhl_t])
    assert set(rep["sports"]) == {"mlb", "nhl"}
    assert rep["sports"]["mlb"]["pnl"] > 0 > rep["sports"]["nhl"]["pnl"]

    scoped = build_report([mlb_t, nhl_t], only_sport="nhl")
    assert set(scoped["sports"]) == {"nhl"} and scoped["sport"] == "nhl"


def test_calibration_buckets():
    legs = ([{"p": 0.1, "status": "WON"}] + [{"p": 0.1, "status": "LOST"}] * 9
            + [{"p": 0.9, "status": "WON"}] * 9 + [{"p": 0.9, "status": "LOST"}])
    buckets = {b["range"]: b for b in calibration_buckets(legs)}
    assert buckets["0.0-0.2"]["n"] == 10 and buckets["0.0-0.2"]["actual"] == 0.1
    assert buckets["0.8-1.0"]["n"] == 10 and buckets["0.8-1.0"]["actual"] == 0.9
    assert buckets["0.8-1.0"]["predicted"] == 0.9


def test_edge_buckets_only_cover_book_priced_legs():
    legs = [{"p": 0.6, "status": "WON", "edge": 0.05},
            {"p": 0.6, "status": "LOST", "edge": 0.04},
            {"p": 0.6, "status": "WON", "edge": -0.02},
            {"p": 0.6, "status": "WON"}]                 # model-priced: no edge
    bands = {b["band"]: b for b in edge_buckets(legs)}
    assert bands["3-6%"]["n"] == 2 and bands["3-6%"]["actual"] == 0.5
    assert bands["negative"]["n"] == 1
    assert sum(b["n"] for b in bands.values()) == 3      # the 4th is excluded
    assert edge_buckets([{"p": 0.5, "status": "WON"}]) == []


def test_settle_tickets_post_hoc(monkeypatch):
    games = [make_game(pk=1, th=5, ta=3),                       # home won
             make_game(pk=2, first_home=0, first_away=0)]        # NRFI hit
    monkeypatch.setattr(MLB, "schedule", lambda d=None: games)
    winner = make_ticket([make_leg("ML", pk=1, pick="Boston Red Sox ML"),
                          make_leg("NRFI", pk=2)])
    loser = make_ticket([make_leg("ML", pk=1, pick="New York Yankees ML")])
    assert settle_tickets([winner, loser]) == 3
    assert winner["status"] == "WON_FULL" and winner["value"] == winner["potential"]
    assert loser["status"] == "DEAD" and loser["value"] == 0.0


def test_settle_leaves_unfinished_games_open(monkeypatch):
    monkeypatch.setattr(MLB, "schedule",
                        lambda d=None: [make_game(pk=1, state="Live", inning=4)])
    t = make_ticket([make_leg("ML", pk=1, pick="Boston Red Sox ML")])
    assert settle_tickets([t]) == 0
    assert t["status"] == "OPEN" and t["legs"][0]["status"] == "PENDING"


def test_settle_routes_each_ticket_to_its_own_sport(monkeypatch):
    monkeypatch.setattr(MLB, "schedule",
                        lambda d=None: [make_game(pk=1, th=5, ta=3)])
    monkeypatch.setattr(NHL, "schedule",
                        lambda d=None: [nhl_game(gid=77, hs=4, as_=2)])
    mlb_t = make_ticket([make_leg("ML", pk=1, pick="Boston Red Sox ML")])
    nhl_t = make_ticket([make_leg("ML", pk=77, pick="Boston Bruins ML")],
                        sport="nhl")
    assert settle_tickets([mlb_t, nhl_t]) == 2
    assert mlb_t["status"] == "WON_FULL" and nhl_t["status"] == "WON_FULL"


def test_sport_filter_limits_settlement(monkeypatch):
    monkeypatch.setattr(NHL, "schedule",
                        lambda d=None: [nhl_game(gid=77, hs=4, as_=2)])
    mlb_t = make_ticket([make_leg("ML", pk=1, pick="Boston Red Sox ML")])
    nhl_t = make_ticket([make_leg("ML", pk=77, pick="Boston Bruins ML")],
                        sport="nhl")
    assert settle_tickets([mlb_t, nhl_t], only_sport="nhl") == 1
    assert nhl_t["status"] == "WON_FULL" and mlb_t["status"] == "OPEN"
