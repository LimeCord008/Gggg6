"""Execution adapters — paper by default, live remains a stub."""

from .config import PAPER_MODE
from .utils import log_row


class PaperAdapter:
    name = "PAPER"
    def place(self, t):   log_row("PLACE", f'{t["family"]}:{t["name"]}', f'{t["combined"]}x'); return True
    def cash_out(self, t, v): log_row("CASHOUT", t["name"], f"${v:.2f}"); return True
    def cancel(self, t):  log_row("CANCEL", t["name"]); return True


class LiveAdapter:
    """Kalshi has no native parlays — wire your book here."""
    name = "LIVE-STUB"
    def place(self, t):    raise NotImplementedError("Wire your book first.")
    def cash_out(self, t, v): raise NotImplementedError
    def cancel(self, t):   raise NotImplementedError


ADAPTER = PaperAdapter() if PAPER_MODE else LiveAdapter()
