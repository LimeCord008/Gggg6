import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@pytest.fixture(autouse=True)
def isolate_cwd(tmp_path, monkeypatch):
    """Run every test in a temp dir so log/state/bankroll files stay out of the repo."""
    monkeypatch.chdir(tmp_path)


# --------------------------------------------------------------------
# MLB (StatsAPI shape)
# --------------------------------------------------------------------

def make_game(pk=1, state="Final", home="Boston Red Sox",
              away="New York Yankees", th=5, ta=3, inning=9,
              first_home=0, first_away=0, home_id=111, away_id=147):
    return {
        "gamePk": pk,
        "status": {"abstractGameState": state, "detailedState": state},
        "teams": {"home": {"team": {"id": home_id, "name": home}},
                  "away": {"team": {"id": away_id, "name": away}}},
        "linescore": {
            "currentInning": inning,
            "teams": {"home": {"runs": th}, "away": {"runs": ta}},
            "innings": [{"home": {"runs": first_home},
                         "away": {"runs": first_away}}],
        },
    }


# --------------------------------------------------------------------
# ESPN scoreboard shape (NFL, NBA)
# --------------------------------------------------------------------

def espn_game(gid="401", state="post", period=4, home="Boston Celtics",
              away="Miami Heat", hs=110, as_=105, h1=28, a1=25,
              home_id="2", away_id="14"):
    def side(which, team, tid, score, first):
        return {"homeAway": which, "team": {"id": tid, "displayName": team},
                "score": str(score), "linescores": [{"value": first}]}
    return {"id": gid,
            "competitions": [{
                "competitors": [side("home", home, home_id, hs, h1),
                                side("away", away, away_id, as_, a1)],
                "status": {"period": period, "type": {"state": state}}}]}


# --------------------------------------------------------------------
# NHL API shape
# --------------------------------------------------------------------

def nhl_game(gid=2024020001, state="OFF", period=3, hs=4, as_=2,
             h1=1, a1=0):
    return {"id": gid, "gameState": state,
            "periodDescriptor": {"number": period},
            "homeTeam": {"abbrev": "BOS", "placeName": {"default": "Boston"},
                         "name": {"default": "Bruins"}, "score": hs},
            "awayTeam": {"abbrev": "MTL", "placeName": {"default": "Montreal"},
                         "name": {"default": "Canadiens"}, "score": as_},
            "linescore": {"byPeriod": [
                {"periodDescriptor": {"number": 1}, "home": h1, "away": a1}]}}


# --------------------------------------------------------------------
# Legs and tickets
# --------------------------------------------------------------------

def make_leg(type_, pk=1, pick="", p=0.6, odds=1.6, status="PENDING", **kw):
    return {"id": f"{type_}{pk}", "type": type_, "game_pk": pk, "pick": pick,
            "game": "New York Yankees @ Boston Red Sox",
            "p": p, "odds": odds, "status": status, **kw}


def make_ticket(legs, family="MAIN", status="OPEN", stake=0.25, combined=None,
                sport="mlb", **kw):
    import math
    combined = combined or round(math.prod(L["odds"] for L in legs), 1)
    return {"id": "t1", "sport": sport, "family": family, "name": "T-1",
            "ts": "2026-08-01T18:00:00+00:00", "stake": stake,
            "combined": combined, "potential": round(stake * combined, 2),
            "legs": legs, "status": status, "value": stake, "peak": stake,
            "rationale": "", **kw}
