"""Live sportsbook prices via The Odds API (the-odds-api.com).

With ODDS_API_KEY set, moneylines and game totals get consensus book prices
(median across returned bookmakers) and are tagged odds_src="book"; the
model's edge vs the de-vigged book probability is logged per priced leg.
Without a key — or on any API failure — every candidate keeps its
model-implied placeholder odds, exactly as before this module existed.
"""

import os
import statistics

import requests

from .config import ODDS_API, ODDS_MARKETS, ODDS_REGIONS, ODDS_SPORT
from .utils import log_row, p_over


def fetch_book_events():
    """All upcoming MLB events with h2h + totals prices, or None on failure."""
    key = os.environ.get("ODDS_API_KEY")
    if not key:
        return None
    try:
        r = requests.get(f"{ODDS_API}/sports/{ODDS_SPORT}/odds",
                         params={"apiKey": key, "regions": ODDS_REGIONS,
                                 "markets": ODDS_MARKETS,
                                 "oddsFormat": "decimal"},
                         timeout=20)
        r.raise_for_status()
        return r.json()
    except Exception as e:
        log_row("ODDS", f"fetch failed: {e}")
        return None


def _median_prices(event, market_key):
    """{outcome name (+point for totals): median decimal price} plus the
    consensus totals line, taken across the event's bookmakers."""
    by_outcome, points = {}, []
    for bm in event.get("bookmakers", []):
        for mkt in bm.get("markets", []):
            if mkt.get("key") != market_key:
                continue
            for oc in mkt.get("outcomes", []):
                if oc.get("price") is None:
                    continue
                key = oc["name"]
                if market_key == "totals":
                    if oc.get("point") is None:
                        continue
                    points.append(oc["point"])
                    key = (oc["name"], oc["point"])
                by_outcome.setdefault(key, []).append(oc["price"])
    prices = {k: round(statistics.median(v), 2) for k, v in by_outcome.items()}
    line = statistics.median(points) if points else None
    return prices, line


def _devig_pair(price_a, price_b):
    """Two-way no-vig probability of side A."""
    ia, ib = 1 / price_a, 1 / price_b
    return ia / (ia + ib)


def price_candidates(main_cands, totals_cands, game_meta):
    """Overlay live book prices onto ML and game-total candidates in place."""
    events = fetch_book_events()
    if events is None:
        log_row("ODDS", "no book prices — model odds in use")
        return 0

    by_matchup = {}
    for ev in events:
        home, away = ev.get("home_team", ""), ev.get("away_team", "")
        if home and away:
            by_matchup[frozenset((home.lower(), away.lower()))] = ev

    priced = 0
    for c in main_cands + totals_cands:
        m = game_meta.get(c["game_pk"])
        if not m:
            continue
        ev = by_matchup.get(frozenset((m["home"].lower(), m["away"].lower())))
        if not ev:
            continue

        if c["type"] == "ML":
            prices, _ = _median_prices(ev, "h2h")
            side = m["home"] if m["home"] in c["pick"] else m["away"]
            other = m["away"] if side == m["home"] else m["home"]
            if side in prices and other in prices:
                book_p = _devig_pair(prices[side], prices[other])
                c["odds"], c["odds_src"] = prices[side], "book"
                c["edge"] = round(c["p"] - book_p, 3)
                c["why"] += f" | book {prices[side]} (p={book_p:.3f}, edge {c['edge']:+.3f})"
                log_row("EDGE", c["pick"], c["edge"])
                priced += 1

        elif c["type"] in ("GTO", "GTU"):
            prices, book_line = _median_prices(ev, "totals")
            if book_line is None:
                continue
            over, under = prices.get(("Over", book_line)), prices.get(("Under", book_line))
            if not (over and under):
                continue
            # reprice the model at the book's posted line so odds and p agree
            po = p_over(book_line, c["lam"])
            c["line"] = book_line
            c["p"] = round(po if c["type"] == "GTO" else 1 - po, 3)
            c["odds"] = over if c["type"] == "GTO" else under
            c["odds_src"] = "book"
            book_p = _devig_pair(over, under)
            book_p = book_p if c["type"] == "GTO" else 1 - book_p
            c["edge"] = round(c["p"] - book_p, 3)
            word = "Over" if c["type"] == "GTO" else "Under"
            c["pick"] = f"{word} {book_line} runs"
            c["why"] += f" | book line {book_line} (p={book_p:.3f}, edge {c['edge']:+.3f})"
            log_row("EDGE", f'{c["pick"]} — {c["game"]}', c["edge"])
            priced += 1

    log_row("ODDS", f"book-priced {priced} candidates")
    return priced
