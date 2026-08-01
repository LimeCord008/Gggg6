from parlay_engine import bankroll
from parlay_engine.config import BANKROLL_START, DAILY_LOSS_LIMIT


def test_starts_from_configured_bankroll():
    b = bankroll.load()
    assert b["balance"] == BANKROLL_START and b["start"] == BANKROLL_START
    assert bankroll.today_pnl() == 0.0
    assert not bankroll.limit_breached()


def test_debit_credit_round_trip():
    bankroll.debit(0.25, "t1")
    assert bankroll.balance() == round(BANKROLL_START - 0.25, 2)
    assert bankroll.today_pnl() == -0.25
    bankroll.credit(1.00, "t1")
    assert bankroll.balance() == round(BANKROLL_START + 0.75, 2)
    assert bankroll.today_pnl() == 0.75


def test_high_water_only_rises():
    bankroll.credit(5.0, "win")
    peak = bankroll.load()["high_water"]
    assert peak == round(BANKROLL_START + 5.0, 2)
    bankroll.debit(3.0, "loss")
    assert bankroll.load()["high_water"] == peak


def test_losing_ticket_credits_nothing_but_still_counts():
    bankroll.debit(0.25, "dead ticket")
    bankroll.credit(0.0, "dead ticket")
    assert bankroll.today_pnl() == -0.25


def test_limit_breached_at_the_threshold():
    bankroll.debit(DAILY_LOSS_LIMIT - 0.01, "almost")
    assert not bankroll.limit_breached()
    bankroll.debit(0.01, "there")
    assert bankroll.limit_breached()


def test_status_reports_remaining_room():
    bankroll.debit(0.50, "t")
    s = bankroll.status()
    assert s["today_pnl"] == -0.50
    assert s["room"] == round(DAILY_LOSS_LIMIT - 0.50, 2)
    assert s["limit_breached"] is False
