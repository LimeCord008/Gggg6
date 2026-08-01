"""Live sportsbook prices via The Odds API (the-odds-api.com).

With ODDS_API_KEY set, moneylines and game totals get consensus book prices
(median across returned bookmakers) and are tagged odds_src="book"; the
model's edge vs the de-vigged book probability is recorded per priced leg so
the slate builder can require a real edge rather than just a high probability.
Without a key — or on any API failure — every candidate keeps its
model-implied placeholder odds.
"""

import os
import statistics

import requests

from .config import MIN_EDGE, ODDS_API, ODDS_MARKETS, ODDS_REGIONS
from .utils import devig_pair, log_row, p_over_normal, p_over_pmf, pmf_vector


def fetch_book_events(sport_key):
    """All upcoming events for a sport with h2h + totals prices, or None."""
    key = os.environ.get("ODDS_API_KEY")
    if not key:
        return None
    try:
        r = requests.get(f"{ODDS_API}/sports/{sport_key}/odds",
                         params={"apiKey": key, "regions": ODDS_REGIONS,
                                 "markets": ODDS_MARKETS,
                                 "oddsFormat": "decimal"},
                         timeout=20)
        r.raise_for_status()
        return r.json()
    except Exception as e:
        log_row("ODDS", f"fetch failed for {sport_key}: {e}")
        return None


def _median_prices(event, market_key):
    """{outcome (+point for totals): median decimal price} and the median line."""
    by_outcome, points = {}, []
    for bm in event.get("bookmakers", []):
        for mkt in bm.get("markets", []):
            if mkt.get("key") != market_key:
                continue
            for oc in mkt.get("outcomes", []):
                if oc.get("price") is None:
                    continue
                name = oc["name"]
                if market_key == "totals":
                    if oc.get("point") is None:
                        continue
                    points.append(oc["point"])
                    name = (oc["name"], oc["point"])
                by_outcome.setdefault(name, []).append(oc["price"])
    prices = {k: round(statistics.median(v), 2) for k, v in by_outcome.items()}
    return prices, (statistics.median(points) if points else None)


def _devig_pair(price_a, price_b):        # kept as the module's own name
    return devig_pair(price_a, price_b)


def _model_p_over(cand, line, sport):
    """Re-ask the model for P(over) at the book's line, in the sport's shape."""
    if cand.get("sigma"):
        return p_over_normal(line, cand["lam"], cand["sigma"])
    return p_over_pmf(line, pmf_vector(cand["lam"]))


def price_candidates(main_cands, totals_cands, game_meta, sport):
    """Overlay live book prices onto ML and game-total candidates, in place."""
    events = fetch_book_events(sport.odds_sport_key)
    if events is None:
        log_row("ODDS", f"no book prices for {sport.key} — model odds in use")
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
                book_p = devig_pair(prices[side], prices[other])
                c["odds"], c["odds_src"] = prices[side], "book"
                c["edge"] = round(c["p"] - book_p, 3)
                c["why"] += (f" | book {prices[side]} (p={book_p:.3f}, "
                             f"edge {c['edge']:+.3f})")
                priced += 1

        elif c["type"] in ("GTO", "GTU"):
            prices, book_line = _median_prices(ev, "totals")
            if book_line is None:
                continue
            over = prices.get(("Over", book_line))
            under = prices.get(("Under", book_line))
            if not (over and under):
                continue
            # reprice the model at the book's posted line so p and odds agree
            po = _model_p_over(c, book_line, sport)
            c["line"] = book_line
            c["p"] = round(po if c["type"] == "GTO" else 1 - po, 3)
            c["odds"] = over if c["type"] == "GTO" else under
            c["odds_src"] = "book"
            book_p = devig_pair(over, under)
            book_p = book_p if c["type"] == "GTO" else 1 - book_p
            c["edge"] = round(c["p"] - book_p, 3)
            word = "Over" if c["type"] == "GTO" else "Under"
            c["pick"] = f"{word} {book_line} {sport.total_unit}"
            c["why"] += (f" | book line {book_line} (p={book_p:.3f}, "
                         f"edge {c['edge']:+.3f})")
            priced += 1

    log_row("ODDS", f"{sport.key}: book-priced {priced} candidates")
    return priced


def apply_edge_gate(cands, min_edge=MIN_EDGE):
    """Drop book-priced candidates that don't clear the required edge.

    A 60% shot at a 60% price is not a bet. Model-priced candidates have no
    book to compare against, so they keep their probability thresholds.
    """
    kept, dropped = [], 0
    for c in cands:
        if c.get("odds_src") == "book" and c.get("edge", 0.0) < min_edge:
            dropped += 1
            continue
        kept.append(c)
    if dropped:
        log_row("EDGE_GATE", f"dropped {dropped} below {min_edge:+.3f}", dropped)
    return kept
