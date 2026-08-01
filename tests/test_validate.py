from parlay_engine import bankroll
from parlay_engine.sports import get_adapter
from parlay_engine.validate import contradictory, validate_and_place

from conftest import make_leg

MLB = get_adapter("mlb")
NHL = get_adapter("nhl")


def cand(type_, pk=1, p=0.6, odds=3.0, **kw):
    c = make_leg(type_, pk=pk, p=p, odds=odds, **kw)
    c.pop("status")
    c["odds_src"] = "model"
    return c


def place(cands, leg_ids, family="MAIN", window=(10.0, 330.0),
          legs_rng=(3, 10), sport=MLB):
    tickets = []
    placed = validate_and_place([{"name": "T", "leg_ids": leg_ids}],
                                {c["id"]: c for c in cands}, tickets,
                                family, 3, window, legs_rng, sport)
    return placed, tickets


def test_contradictory_pairs():
    gto, gtu = cand("GTO"), cand("GTU")
    assert contradictory(gto, gtu) and contradictory(gtu, gto)
    assert contradictory(cand("YRFI"), cand("NRFI"))
    assert contradictory(cand("F1O"), cand("F1U"))
    assert contradictory(cand("P1O"), cand("P1U"))
    tto_h = cand("TTO", side="home")
    ttu_h, ttu_a = cand("TTU", side="home"), cand("TTU", side="away")
    assert contradictory(tto_h, ttu_h)
    assert not contradictory(tto_h, ttu_a)
    assert not contradictory(cand("ML"), gto)


def test_ml_rejected_from_totals_pool():
    cands = [cand("ML", pk=1), cand("NRFI", pk=2), cand("GTU", pk=3)]
    placed, tickets = place(cands, [c["id"] for c in cands], family="TOTALS")
    # ML leg stripped -> only 2 clean legs -> below minimum -> stand down
    assert placed == 0 and tickets == []


def test_legal_types_are_per_sport():
    """NRFI is a baseball market; it must not survive in an NHL ticket."""
    cands = [cand("NRFI", pk=1), cand("P1U", pk=2), cand("GTU", pk=3),
             cand("TTU", pk=4, side="home")]
    placed, tickets = place(cands, [c["id"] for c in cands],
                            family="TOTALS", sport=NHL)
    assert placed == 1
    assert "NRFI" not in {L["type"] for L in tickets[0]["legs"]}
    assert len(tickets[0]["legs"]) == 3
    assert tickets[0]["sport"] == "nhl"


def test_max_two_legs_per_game():
    cands = [cand("NRFI", pk=1), cand("F1U", pk=1), cand("TTU", pk=1, side="home"),
             cand("GTU", pk=2), cand("NRFI", pk=3)]
    placed, tickets = place(cands, [c["id"] for c in cands], family="TOTALS")
    assert placed == 1
    assert len([L for L in tickets[0]["legs"] if L["game_pk"] == 1]) == 2


def test_contradictory_leg_dropped():
    cands = [cand("GTO", pk=1), cand("GTU", pk=1),
             cand("NRFI", pk=2), cand("NRFI", pk=3)]
    placed, tickets = place(cands, [c["id"] for c in cands], family="TOTALS")
    assert placed == 1
    assert [L["type"] for L in tickets[0]["legs"] if L["game_pk"] == 1] == ["GTO"]


def test_odds_window_stand_down():
    cands = [cand("ML", pk=1, odds=1.5), cand("ML", pk=2, odds=1.5),
             cand("ML", pk=3, odds=1.5)]   # 3.4x, below the 10x floor
    placed, tickets = place(cands, [c["id"] for c in cands])
    assert placed == 0 and tickets == []


def test_happy_path_ticket_shape():
    cands = [cand("ML", pk=1, odds=3.0),
             cand("K", pk=2, odds=2.0, line=5.5, player_id=9),
             cand("HR", pk=3, odds=3.0, player_id=8)]
    placed, tickets = place(cands, [c["id"] for c in cands])
    assert placed == 1
    t = tickets[0]
    assert t["combined"] == 18.0 and t["stake"] == 0.25
    assert t["potential"] == 4.5 and t["sport"] == "mlb"
    assert all(L["status"] == "PENDING" for L in t["legs"])
    assert t["legs"][1]["line"] == 5.5 and t["legs"][1]["player_id"] == 9


def test_placement_debits_bankroll():
    start = bankroll.balance()
    cands = [cand("ML", pk=1, odds=3.0), cand("ML", pk=2, odds=3.0),
             cand("ML", pk=3, odds=3.0)]
    placed, _ = place(cands, [c["id"] for c in cands])
    assert placed == 1
    assert bankroll.balance() == round(start - 0.25, 2)


def test_daily_loss_limit_blocks_placement():
    bankroll.debit(3.00, "yesterday's optimism")     # breaches the $2 limit today
    assert bankroll.limit_breached()
    cands = [cand("ML", pk=1, odds=3.0), cand("ML", pk=2, odds=3.0),
             cand("ML", pk=3, odds=3.0)]
    placed, tickets = place(cands, [c["id"] for c in cands])
    assert placed == 0 and tickets == []
