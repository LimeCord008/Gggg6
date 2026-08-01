"""MLB StatsAPI fetchers: schedule, pitchers, batters, teams, bullpens, lineups."""

from datetime import datetime, timedelta

import requests

from .config import LEAGUE_RPG, MLB, TXN_LOOKBACK_DAYS


def schedule_for(date_str):
    """Schedule for a YYYY-MM-DD date, hydrated for the engine's needs.

    `lineups` is only populated once a team posts its card (typically 1-3h
    before first pitch); the model degrades to a neutral multiplier without it.
    """
    r = requests.get(f"{MLB}/schedule",
                     params={"sportId": 1, "date": date_str,
                             "hydrate": "probablePitcher,team,linescore,venue,lineups"},
                     timeout=20)
    r.raise_for_status()
    out = []
    for day in r.json().get("dates", []):
        out.extend(day.get("games", []))
    return out


def schedule_today():
    return schedule_for(datetime.now().strftime("%Y-%m-%d"))


_pitcher_cache = {}

def pitcher_stats(pid):
    if not pid:
        return {}
    if pid in _pitcher_cache:
        return _pitcher_cache[pid]
    try:
        r = requests.get(f"{MLB}/people/{pid}/stats",
                         params={"stats": "season", "group": "pitching"}, timeout=20)
        sp = r.json()["stats"][0]["splits"]
        s = sp[0]["stat"] if sp else {}
        gs = int(s.get("gamesStarted", 0) or 0)
        ip = _innings(s.get("inningsPitched"))
        out = {"era": float(s.get("era", 99) or 99),
               "whip": float(s.get("whip", 9) or 9),
               "hr9": float(s.get("homeRunsPer9", 9) or 9),
               "k9": float(s.get("strikeoutsPer9Inn", 0) or 0),
               "k_per_start": (int(s.get("strikeOuts", 0)) / gs) if gs else 0,
               # how deep this starter actually goes; league average is ~5.2
               "ip_per_start": (ip / gs) if gs and ip else 5.2}
    except Exception:
        return {}
    _pitcher_cache[pid] = out
    return out


def _innings(ip_str):
    """MLB reports innings as 182.1 meaning 182 and 1/3 innings."""
    if ip_str in (None, ""):
        return 0.0
    try:
        whole, _, frac = str(ip_str).partition(".")
        return int(whole) + (int(frac) / 3 if frac else 0.0)
    except Exception:
        return 0.0


def batter_last7(pid):
    try:
        r = requests.get(f"{MLB}/people/{pid}/stats",
                         params={"stats": "gameLog", "group": "hitting",
                                 "season": datetime.now().year}, timeout=20)
        splits = r.json()["stats"][0]["splits"][-7:]
        ab = sum(int(s["stat"].get("atBats", 0)) for s in splits)
        h = sum(int(s["stat"].get("hits", 0)) for s in splits)
        hr = sum(int(s["stat"].get("homeRuns", 0)) for s in splits)
        avg = h / ab if ab else 0
        tag = "HOT" if (avg >= .300 or hr >= 2) else "COLD" if avg < .180 else "NEUTRAL"
        return {"avg7": round(avg, 3), "hr7": hr, "tag": tag}
    except Exception:
        return {"avg7": 0, "hr7": 0, "tag": "UNKNOWN"}


_team_cache = {}

def team_run_rates(team_id):
    """Season runs/game scored + allowed, blended with last-7 scored."""
    if team_id in _team_cache:
        return _team_cache[team_id]
    out = {"off": LEAGUE_RPG, "def": LEAGUE_RPG, "recent_off": LEAGUE_RPG}
    try:
        h = requests.get(f"{MLB}/teams/{team_id}/stats",
                         params={"stats": "season", "group": "hitting"},
                         timeout=20).json()["stats"][0]["splits"][0]["stat"]
        g = int(h.get("gamesPlayed", 0) or 1)
        out["off"] = int(h.get("runs", 0)) / g
        p = requests.get(f"{MLB}/teams/{team_id}/stats",
                         params={"stats": "season", "group": "pitching"},
                         timeout=20).json()["stats"][0]["splits"][0]["stat"]
        out["def"] = int(p.get("runs", 0)) / int(p.get("gamesPlayed", g) or g)
        # last 7 finals
        end = datetime.now().strftime("%Y-%m-%d")
        start = (datetime.now() - timedelta(days=14)).strftime("%Y-%m-%d")
        sched = requests.get(f"{MLB}/schedule",
                             params={"sportId": 1, "teamId": team_id,
                                     "startDate": start, "endDate": end},
                             timeout=20).json()
        runs, n = 0, 0
        for day in sched.get("dates", []):
            for gm in day.get("games", []):
                if gm["status"]["abstractGameState"] != "Final":
                    continue
                side = "home" if gm["teams"]["home"]["team"]["id"] == team_id else "away"
                runs += gm["teams"][side].get("score", 0)
                n += 1
        if n:
            out["recent_off"] = runs / min(n, 7) if n >= 7 else runs / n
    except Exception:
        pass
    _team_cache[team_id] = out
    return out


_bullpen_cache = {}

def bullpen_era(team_id):
    """Relief-only ERA for a team.

    Bullpens throw roughly 3.5 of 9 innings, so pricing a game entirely off the
    starter misses a third of it. StatsAPI's relief split is the ideal source;
    when it isn't available we fall back to the team's overall pitching ERA,
    which is a blend of starters and relievers rather than nothing at all.
    """
    if team_id in _bullpen_cache:
        return _bullpen_cache[team_id]
    era = None
    try:
        r = requests.get(f"{MLB}/teams/{team_id}/stats",
                         params={"stats": "statSplits", "sitCodes": "rp",
                                 "group": "pitching",
                                 "season": datetime.now().year}, timeout=20)
        splits = r.json()["stats"][0]["splits"]
        if splits:
            era = float(splits[0]["stat"].get("era", 0) or 0) or None
    except Exception:
        pass
    if era is None:
        try:
            s = requests.get(f"{MLB}/teams/{team_id}/stats",
                             params={"stats": "season", "group": "pitching"},
                             timeout=20).json()["stats"][0]["splits"][0]["stat"]
            era = float(s.get("era", 0) or 0) or None
        except Exception:
            pass
    era = era or LEAGUE_RPG
    _bullpen_cache[team_id] = era
    return era


_top_hitters_cache = {}

def team_top_hitters(team_id, limit=8):
    """IDs of a team's best bats by OPS — the yardstick for lineup strength.

    One call per team per run, rather than a stat lookup for all 9 posted
    starters (which would be ~270 calls on a full slate).
    """
    if team_id in _top_hitters_cache:
        return _top_hitters_cache[team_id]
    ids = set()
    try:
        r = requests.get(f"{MLB}/teams/{team_id}/leaders",
                         params={"leaderCategories": "onBasePlusSlugging",
                                 "season": datetime.now().year,
                                 "limit": limit}, timeout=20)
        for cat in r.json().get("teamLeaders", []):
            for ld in cat.get("leaders", []):
                pid = (ld.get("person") or {}).get("id")
                if pid:
                    ids.add(pid)
    except Exception:
        pass
    _top_hitters_cache[team_id] = ids
    return ids


def lineup_strength(game, side, team_id):
    """Multiplier for how much of a team's best offense is actually starting.

    Baseline is 5 of the top 8 OPS bats in the card; each one above or below
    that moves the expected runs by 3%, clamped to +/-15%. Returns 1.0 when
    the lineup hasn't been posted yet, which is the common case for early builds.
    """
    lineups = game.get("lineups") or {}
    players = lineups.get("homePlayers" if side == "home" else "awayPlayers") or []
    if not players:
        return 1.0
    top = team_top_hitters(team_id)
    if not top:
        return 1.0
    present = sum(1 for p in players if p.get("id") in top)
    return max(0.85, min(1.15, 1.0 + (present - 5) * 0.03))


def hr_leaders(limit=60):
    try:
        r = requests.get(f"{MLB}/stats/leaders",
                         params={"leaderCategories": "homeRuns", "sportId": 1,
                                 "season": datetime.now().year, "limit": limit},
                         timeout=20)
        return r.json()["leagueLeaders"][0]["leaders"]
    except Exception:
        return []


def recent_transaction_flags():
    end = datetime.now().strftime("%Y-%m-%d")
    start = (datetime.now() - timedelta(days=TXN_LOOKBACK_DAYS)).strftime("%Y-%m-%d")
    flags = {}
    try:
        r = requests.get(f"{MLB}/transactions",
                         params={"startDate": start, "endDate": end}, timeout=20)
        for t in r.json().get("transactions", []):
            p = t.get("person") or {}
            if p.get("id"):
                flags[p["id"]] = f'{p.get("fullName","?")} ({t.get("typeDesc","move")})'
    except Exception:
        pass
    return flags


def boxscore(game_pk):
    r = requests.get(f"{MLB}/game/{game_pk}/boxscore", timeout=20)
    r.raise_for_status()
    return r.json()
