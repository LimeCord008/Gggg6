"""Bankroll ledger and the daily loss limit.

Every placement debits, every settlement credits, and the day's realized P/L
gates new placements. Open tickets are never force-closed by the limit — that
stays a manual call via the kill switch.
"""

from datetime import datetime

from .config import BANKROLL_FILE, BANKROLL_START, DAILY_LOSS_LIMIT
from .utils import load_json, log_row, save_json


def _today():
    return datetime.now().strftime("%Y-%m-%d")


def load():
    b = load_json(BANKROLL_FILE, None)
    if not b:
        b = {"start": BANKROLL_START, "balance": BANKROLL_START,
             "high_water": BANKROLL_START, "days": {}}
        save_json(BANKROLL_FILE, b)
    b.setdefault("days", {})
    return b


def save(b):
    save_json(BANKROLL_FILE, b)


def _day(b):
    return b["days"].setdefault(_today(), {"staked": 0.0, "returned": 0.0})


def debit(amount, note=""):
    b = load()
    b["balance"] = round(b["balance"] - amount, 2)
    d = _day(b)
    d["staked"] = round(d["staked"] + amount, 2)
    save(b)
    log_row("BANKROLL", f"debit {note}", f"-{amount:.2f}")
    return b["balance"]


def credit(amount, note=""):
    b = load()
    b["balance"] = round(b["balance"] + amount, 2)
    b["high_water"] = round(max(b.get("high_water", b["balance"]), b["balance"]), 2)
    d = _day(b)
    d["returned"] = round(d["returned"] + amount, 2)
    save(b)
    if amount:
        log_row("BANKROLL", f"credit {note}", f"+{amount:.2f}")
    return b["balance"]


def balance():
    return load()["balance"]


def today_pnl(b=None):
    b = b or load()
    d = b["days"].get(_today(), {"staked": 0.0, "returned": 0.0})
    return round(d["returned"] - d["staked"], 2)


def limit_breached(b=None):
    """True once today's realized losses reach the configured limit."""
    return today_pnl(b) <= -abs(DAILY_LOSS_LIMIT)


def status():
    b = load()
    pnl = today_pnl(b)
    return {"balance": b["balance"], "start": b["start"],
            "high_water": b.get("high_water", b["balance"]),
            "today_pnl": pnl, "limit": DAILY_LOSS_LIMIT,
            "limit_breached": limit_breached(b),
            "room": round(DAILY_LOSS_LIMIT + pnl, 2)}
