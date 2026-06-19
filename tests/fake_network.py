"""Offline fake for the MLB / ESPN / Anthropic HTTP calls the engine makes.

The engine reaches the network only through the module-level ``requests``
object (``eng.requests.get`` / ``.post``). Swapping that object for ``Router``
lets the whole slate-build pipeline run with zero network access, driven by the
JSON fixtures in ``tests/fixtures`` plus the small stat builders below.
"""

import json
import pathlib
from types import SimpleNamespace

import parlay_engine_v2 as eng

FIX = pathlib.Path(__file__).parent / "fixtures"


def _load(name):
    return json.loads((FIX / name).read_text())


class FakeResponse:
    def __init__(self, payload, status=200):
        self._payload = payload
        self.status_code = status
        self.text = json.dumps(payload)

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise eng.requests.HTTPError(f"HTTP {self.status_code}")


def resp(payload, status=200):
    return FakeResponse(payload, status)


# --- stat-shape builders (match the real statsapi nesting the engine reads) ---

def _pitcher(era, whip, hr9, k9, so, gs):
    return {"stats": [{"splits": [{"stat": {
        "era": era, "whip": whip, "homeRunsPer9": hr9,
        "strikeoutsPer9Inn": k9, "strikeOuts": so, "gamesStarted": gs}}]}]}


def _team(runs, games):
    return {"stats": [{"splits": [{"stat": {
        "runs": runs, "gamesPlayed": games}}]}]}


def _batter(games):  # games: list of (atBats, hits, homeRuns) tuples
    return {"stats": [{"splits": [
        {"stat": {"atBats": ab, "hits": h, "homeRuns": hr}} for ab, h, hr in games]}]}


# Two games: Coors (high run env, bad starters) + Oracle (pitchers' duel).
PITCHERS = {
    5001: _pitcher(5.0, 1.40, 1.4, 7.0, 80, 15),    # Coors home — no K prop
    5002: _pitcher(5.2, 1.45, 1.5, 6.5, 70, 15),    # Coors away — leaky (HR bump)
    5003: _pitcher(2.5, 1.00, 0.6, 10.5, 120, 15),  # Oracle home — K prop
    5004: _pitcher(2.5, 1.05, 0.7, 10.2, 118, 15),  # Oracle away — K prop
}
BATTERS = {
    6001: _batter([(4, 2, 1), (4, 1, 1), (4, 2, 0), (4, 1, 1),
                   (4, 1, 0), (4, 2, 0), (4, 1, 0)]),   # .357, 3 HR -> HOT
    6002: _batter([(4, 1, 0), (4, 1, 0), (4, 1, 1), (4, 1, 0),
                   (4, 1, 0), (4, 1, 0), (4, 1, 0)]),   # .250, 1 HR -> NEUTRAL
}
TEAMS = {  # team_id: (off_runs, off_games, def_runs, def_games)
    101: (550, 100, 550, 100),   # Rockies
    102: (500, 100, 450, 100),   # Dodgers
    201: (300, 100, 320, 100),   # Giants
    202: (300, 100, 320, 100),   # Padres
}
HEADLINES = {"articles": [
    {"headline": "League notes and weekend recap"},
    {"headline": "Playoff race tightens down the stretch"},
]}


class Router:
    """Routes eng.requests.get(...) to the right fixture by URL + params."""

    HTTPError = Exception  # so FakeResponse.raise_for_status has something to raise

    def get(self, url, params=None, timeout=None, **kw):
        p = params or {}
        if "/schedule" in url:
            # team_run_rates() asks for a team's recent finals; return none so
            # recent_off falls back to the league default.
            if "teamId" in p:
                return resp({"dates": []})
            return resp(_load("schedule.json"))
        if "/people/" in url and "/stats" in url:
            pid = int(url.split("/people/")[1].split("/")[0])
            if p.get("group") == "pitching":
                return resp(PITCHERS.get(pid, {"stats": [{"splits": []}]}))
            return resp(BATTERS.get(pid, {"stats": [{"splits": []}]}))
        if "/teams/" in url and "/stats" in url:
            tid = int(url.split("/teams/")[1].split("/")[0])
            off, og, df, dg = TEAMS[tid]
            return resp(_team(off, og) if p.get("group") == "hitting"
                        else _team(df, dg))
        if "/stats/leaders" in url:
            return resp(_load("hr_leaders.json"))
        if "/transactions" in url:
            return resp({"transactions": []})
        if "/injuries" in url:
            return resp({"injuries": []})
        if "/news" in url:
            return resp(HEADLINES)
        if "/boxscore" in url:
            return resp({"teams": {"home": {"players": {}},
                                   "away": {"players": {}}}})
        raise AssertionError(f"unexpected offline GET: {url} {p}")

    def post(self, url, **kw):
        raise AssertionError(
            "offline mode blocks network POST — stub eng.claude_build instead")


def install(monkeypatch):
    """pytest variant: swap eng.requests, auto-undone after the test."""
    router = Router()
    monkeypatch.setattr(
        eng, "requests",
        SimpleNamespace(get=router.get, post=router.post, HTTPError=Exception))
    eng._team_cache.clear()
    return router


def install_no_mp():
    """Script variant (demo_offline.py): swap eng.requests permanently."""
    router = Router()
    eng.requests = SimpleNamespace(
        get=router.get, post=router.post, HTTPError=Exception)
    eng._team_cache.clear()
    return router


def greedy_claude(cands, family, cap, window, legs_rng, extra_rules):
    """Deterministic stand-in for the Claude ticket architect.

    Greedily stacks the longest-odds legs (respecting max legs/game and the leg
    count range) until the combined odds land inside the family's window. Returns
    [] if the window can't be reached — which is exactly what TOTALS does, since
    its safe favorites can't multiply up to the 10x floor.
    """
    lo, hi = window
    mn, mx = legs_rng
    per_game, legs, prod = {}, [], 1.0
    for c in sorted(cands, key=lambda c: -c["odds"]):
        if len(legs) >= mx:
            break
        if per_game.get(c["game_pk"], 0) >= eng.MAX_LEGS_PER_GAME:
            continue
        if prod * c["odds"] > hi and len(legs) >= mn:
            continue
        legs.append(c)
        prod *= c["odds"]
        per_game[c["game_pk"]] = per_game.get(c["game_pk"], 0) + 1
        if prod >= lo and len(legs) >= mn:
            break
    if len(legs) < mn or not (lo <= round(prod, 1) <= hi):
        return []
    return [{"name": f"{family}-demo",
             "leg_ids": [c["id"] for c in legs],
             "rationale": "offline greedy demo ticket"}]
