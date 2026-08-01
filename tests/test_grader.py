import parlay_engine.grader as grader
from parlay_engine.grader import build_report, calibration_buckets, settle_tickets

from conftest import make_game, make_leg, make_ticket


def test_build_report_family_math():
    hit = make_ticket([make_leg("ML", status="WON"), make_leg("K", pk=2, status="WON")],
                      status="WON_FULL", combined=12.0)
    hit["value"] = hit["potential"]                      # 1.20 on 0.10
    dead = make_ticket([make_leg("NRFI", status="LOST")],
                       family="TOTALS", status="DEAD")
    dead["value"] = 0.0
    cashed = make_ticket([make_leg("ML", status="WON"),
                          make_leg("HR", pk=2, p=0.2, status="LOST")],
                         status="CASHED", combined=20.0, cashed=0.35)
    rep = build_report([hit, dead, cashed])

    main = rep["families"]["MAIN"]
    assert main["tickets"] == 2 and main["full_hits"] == 1 and main["rug_pulls"] == 1
    assert main["staked"] == 0.2 and main["returned"] == 1.55
    assert main["pnl"] == 1.35 and main["roi"] == round(1.35 / 0.2, 3)
    tot = rep["families"]["TOTALS"]
    assert tot["dead"] == 1 and tot["returned"] == 0.0 and tot["pnl"] == -0.1

    assert rep["leg_types"]["ML"] == {"n": 2, "wins": 2, "hit_rate": 1.0,
                                      "predicted_p": 0.6}
    assert rep["leg_types"]["NRFI"]["hit_rate"] == 0.0


def test_calibration_buckets():
    legs = ([{"p": 0.1, "status": "WON"}] + [{"p": 0.1, "status": "LOST"}] * 9
            + [{"p": 0.9, "status": "WON"}] * 9 + [{"p": 0.9, "status": "LOST"}])
    buckets = {b["range"]: b for b in calibration_buckets(legs)}
    assert buckets["0.0-0.2"]["n"] == 10 and buckets["0.0-0.2"]["actual"] == 0.1
    assert buckets["0.8-1.0"]["n"] == 10 and buckets["0.8-1.0"]["actual"] == 0.9
    assert buckets["0.8-1.0"]["predicted"] == 0.9


def test_settle_tickets_post_hoc(monkeypatch):
    games = [make_game(pk=1, th=5, ta=3),                       # home won
             make_game(pk=2, first_home=0, first_away=0)]        # NRFI hit
    monkeypatch.setattr(grader, "schedule_for", lambda d: games)
    winner = make_ticket([make_leg("ML", pk=1, pick="Boston Red Sox ML"),
                          make_leg("NRFI", pk=2)])
    loser = make_ticket([make_leg("ML", pk=1, pick="New York Yankees ML")])
    settled = settle_tickets([winner, loser])
    assert settled == 3
    assert winner["status"] == "WON_FULL" and winner["value"] == winner["potential"]
    assert loser["status"] == "DEAD" and loser["value"] == 0.0


def test_settle_leaves_unfinished_games_open(monkeypatch):
    monkeypatch.setattr(grader, "schedule_for",
                        lambda d: [make_game(pk=1, state="Live", inning=4)])
    t = make_ticket([make_leg("ML", pk=1, pick="Boston Red Sox ML")])
    assert settle_tickets([t]) == 0
    assert t["status"] == "OPEN"
    assert t["legs"][0]["status"] == "PENDING"
