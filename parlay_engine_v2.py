"""
PARLAY ENGINE v2 — three ticket families, rug-pull monitor, kill switch
=======================================================================
TICKET FAMILIES (pools are disjoint — cross-mixing is impossible):
  MAIN   — moneylines, K props, HR props.            Max 3, window 10x-330x
  TOTALS — first-inning scores (0.5 / 1.5 lines),    Max 3, window 10x-330x
           game totals, team totals. NEVER contains
           a moneyline leg — hard rule, enforced by
           pool separation AND the validator.
  CRUNCH — live tickets built ONLY from close games  Max 2/day, window 3x-60x
           (within 1 run) in innings 5-9: low-odds
           legs on the current leaders, parlayed for
           the multiplier.

All tickets: $0.10 stake, 3-10 legs (CRUNCH: 3-5). Worst case per slate:
8 tickets = $0.80 at risk.

DEEP-ANALYSIS TOTALS MODEL (this is what feeds "how many runs"):
  - Blends season + last-7-games runs scored/allowed per team
  - Adjusts for opposing starter (ERA-scaled) and park run factor
  - Produces lambda (expected runs) per side -> Poisson probabilities
    for game totals, team totals, and 1st-inning lines
    (1st inning runs ~15% above an average inning — top of the order)
  - Only emits a totals candidate when model probability >= ~0.57,
    except cheap "glue" legs (e.g. U1.5 runs 1st) used to fill tickets
  Model probs are real; the decimal ODDS remain placeholders until
  live book prices are piped in.

RUG PULL: every 30s, cash at 4x stake or trail 30% off peak (arms at 2x).
KILL: kill() voids everything — Ctrl+C and Telegram /kill.
PAPER mode default. ExecutionAdapter live calls remain a stub.

Setup: pip install requests | Secrets: ANTHROPIC_API_KEY (+ Telegram optional)
Telegram: /tickets /parlay_report /kill
"""

import csv
import json
import math
import os
import signal
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone

import requests

# ====================================================================
# CONFIG
# ====================================================================

PAPER_MODE = True
STAKE = 0.10

MAX_MAIN_TICKETS = 3
MAX_TOTALS_TICKETS = 3
LEGS_MIN, LEGS_MAX = 3, 10
ODDS_WINDOW = (10.0, 330.0)
MAX_LEGS_PER_GAME = 2

CRUNCH_MAX_PER_DAY = 2
CRUNCH_LEGS = (3, 5)
CRUNCH_ODDS = (3.0, 60.0)        # leaders are low-odds legs; window is lower
CRUNCH_INNINGS = (5, 9)
CRUNCH_MAX_DIFF = 1              # "close" = within 1 run

CASHOUT_MULT = 4.0
TRAIL_ARM_MULT = 2.0
TRAIL_PCT = 0.30
CASHOUT_HAIRCUT = 0.93
MONITOR_SECONDS = 30
SLATE_BUILD_LEAD_MIN = 75
TXN_LOOKBACK_DAYS = 3

CLAUDE_MODEL = "claude-haiku-4-5-20251001"
VIG, VIG_PROPS = 1.05, 1.10
LEAGUE_RPG = 4.5
TOTALS_MIN_P = 0.57              # "very accurately": only strong model signals

MLB = "https://statsapi.mlb.com/api/v1"
ESPN = "https://site.api.espn.com/apis/site/v2/sports/baseball/mlb"

TICKETS_FILE = "parlay_tickets.json"
LOG_FILE = "parlay_log.csv"
STATE_FILE = "parlay_state.json"

TOTALS_TYPES = {"NRFI", "YRFI", "F1O", "F1U", "GTO", "GTU", "TTO", "TTU"}
MAIN_TYPES = {"ML", "K", "HR"}

PARK_HR = {
    "Coors Field": 1.30, "Great American Ball Park": 1.20,
    "Yankee Stadium": 1.12, "Citizens Bank Park": 1.10,
    "Globe Life Field": 1.05, "Sutter Health Park": 1.10,
    "Las Vegas Ballpark": 1.25,
    "Oracle Park": 0.82, "T-Mobile Park": 0.88,
    "Petco Park": 0.90, "loanDepot park": 0.90,
}
# Run-scoring park factors are milder than HR factors
PARK_RUNS = {
    "Coors Field": 1.18, "Great American Ball Park": 1.08,
    "Yankee Stadium": 1.04, "Citizens Bank Park": 1.04,
    "Las Vegas Ballpark": 1.12, "Sutter Health Park": 1.05,
    "Oracle Park": 0.92, "T-Mobile Park": 0.94,
    "Petco Park": 0.94, "loanDepot park": 0.94,
}

# ====================================================================
# SMALL UTILS
# ====================================================================

def now_iso():
    return datetime.now(timezone.utc).isoformat()


def log_row(event, detail, value=""):
    new = not os.path.exists(LOG_FILE)
    with open(LOG_FILE, "a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["ts", "event", "detail", "value"])
        w.writerow([now_iso(), event, detail, value])


def tg_send(msg):
    tok, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not tok or not chat:
        return
    try:
        requests.post(f"https://api.telegram.org/bot{tok}/sendMessage",
                      json={"chat_id": chat, "text": msg}, timeout=10)
    except Exception:
        pass


def load_json(path, default):
    return json.load(open(path)) if os.path.exists(path) else default


def save_json(path, data):
    json.dump(data, open(path, "w"), indent=1)


def pois_cdf(k, lam):
    if k < 0:
        return 0.0
    return math.exp(-lam) * sum(lam ** i / math.factorial(i)
                                for i in range(int(k) + 1))


def p_over(line, lam):
    """P(X > line) for half-lines, X ~ Poisson(lam)."""
    return 1 - pois_cdf(math.floor(line), lam)


def _odds(p, vig=VIG):
    return round(1 / max(0.01, min(0.97, p)) / vig, 2)

# ====================================================================
# MLB DATA
# ====================================================================

def schedule_today():
    d = datetime.now().strftime("%Y-%m-%d")
    r = requests.get(f"{MLB}/schedule",
                     params={"sportId": 1, "date": d,
                             "hydrate": "probablePitcher,team,linescore,venue"},
                     timeout=20)
    r.raise_for_status()
    out = []
    for day in r.json().get("dates", []):
        out.extend(day.get("games", []))
    return out


def pitcher_stats(pid):
    if not pid:
        return {}
    try:
        r = requests.get(f"{MLB}/people/{pid}/stats",
                         params={"stats": "season", "group": "pitching"}, timeout=20)
        sp = r.json()["stats"][0]["splits"]
        s = sp[0]["stat"] if sp else {}
        gs = int(s.get("gamesStarted", 0) or 0)
        return {"era": float(s.get("era", 99) or 99),
                "whip": float(s.get("whip", 9) or 9),
                "hr9": float(s.get("homeRunsPer9", 9) or 9),
                "k9": float(s.get("strikeoutsPer9Inn", 0) or 0),
                "k_per_start": (int(s.get("strikeOuts", 0)) / gs) if gs else 0}
    except Exception:
        return {}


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

# ====================================================================
# ESPN — injuries + headlines
# ====================================================================

def espn_injury_names():
    names = set()
    try:
        data = requests.get(f"{ESPN}/injuries", timeout=20).json()
        def walk(x):
            if isinstance(x, dict):
                a = x.get("athlete")
                if isinstance(a, dict) and a.get("displayName"):
                    names.add(a["displayName"].lower())
                for v in x.values():
                    walk(v)
            elif isinstance(x, list):
                for v in x:
                    walk(v)
        walk(data)
    except Exception:
        pass
    return names


def espn_headlines():
    try:
        arts = requests.get(f"{ESPN}/news", params={"limit": 30},
                            timeout=20).json().get("articles", [])
        return [a.get("headline", "") for a in arts]
    except Exception:
        return []

# ====================================================================
# DEEP-ANALYSIS RUN MODEL (totals family)
# ====================================================================

def game_run_model(meta):
    """Expected runs per side via blended rates, starter, and park.
    Honest note: starter quality partially overlaps team RA — this is a
    calibrated heuristic, not a market-beating projection by itself."""
    pr = PARK_RUNS.get(meta["venue"], 1.0)
    ho = team_run_rates(meta["home_id"])
    ao = team_run_rates(meta["away_id"])
    h_off = 0.6 * ho["off"] + 0.4 * ho["recent_off"]
    a_off = 0.6 * ao["off"] + 0.4 * ao["recent_off"]

    def starter_adj(opp_sp):
        era = (opp_sp or {}).get("era", LEAGUE_RPG)
        return max(0.75, min(1.30, (era / 4.3) ** 0.6))

    lam_home = h_off * (ao["def"] / LEAGUE_RPG) ** 0.5 * starter_adj(meta["as"]) * pr
    lam_away = a_off * (ho["def"] / LEAGUE_RPG) ** 0.5 * starter_adj(meta["hs"]) * pr
    lam_total = lam_home + lam_away
    lam_first = lam_total / 9 * 1.15   # 1st inning scores above-average (top of order)
    return {"lam_home": round(lam_home, 2), "lam_away": round(lam_away, 2),
            "lam_total": round(lam_total, 2), "lam_first": round(lam_first, 2),
            "park_runs": pr,
            "form": f'off R/G blend H {h_off:.1f} / A {a_off:.1f}'}

# ====================================================================
# CANDIDATE BUILDERS (odds = PLACEHOLDERS until live prices)
# ====================================================================

def build_candidates(games):
    """MAIN family pool (ML / K / HR) + per-game metadata."""
    txn = recent_transaction_flags()
    injured = espn_injury_names()
    heads = " | ".join(espn_headlines()).lower()
    cands, excluded, game_meta = [], [], {}

    def blocked(pid, name):
        if pid in txn:
            return f"roster move: {txn[pid]}"
        n = (name or "").lower()
        if n and n in injured:
            return "ESPN injury report"
        last = n.split()[-1] if n else ""
        if last and len(last) > 3 and last in heads:
            return "in breaking headlines"
        return ""

    for g in games:
        pk = g["gamePk"]
        home, away = g["teams"]["home"], g["teams"]["away"]
        venue = (g.get("venue") or {}).get("name", "")
        hsp = home.get("probablePitcher") or {}
        asp = away.get("probablePitcher") or {}
        hs, as_ = pitcher_stats(hsp.get("id")), pitcher_stats(asp.get("id"))
        game_meta[pk] = {"home": home["team"]["name"], "away": away["team"]["name"],
                         "home_id": home["team"]["id"], "away_id": away["team"]["id"],
                         "venue": venue, "pf": PARK_HR.get(venue, 1.0),
                         "hs": hs, "as": as_, "hsp": hsp, "asp": asp}
        label = f'{away["team"]["name"]} @ {home["team"]["name"]}'

        for sp, tag in ((hsp, "home"), (asp, "away")):
            why = blocked(sp.get("id"), sp.get("fullName"))
            if why:
                excluded.append(f'{sp.get("fullName")} — {why}')
                game_meta[pk][f"{tag}_blocked"] = True

        if hs and as_ and not game_meta[pk].get("home_blocked") \
           and not game_meta[pk].get("away_blocked"):
            h_score = (4.5 - hs["era"]) + (1.30 - hs["whip"]) * 2 + 0.25
            a_score = (4.5 - as_["era"]) + (1.30 - as_["whip"]) * 2
            p = max(0.42, min(0.62, 0.5 + (h_score - a_score) * 0.04))
            side = game_meta[pk]["home"] if p >= 0.5 else game_meta[pk]["away"]
            p = p if p >= 0.5 else 1 - p
            cands.append({"id": f"ML{pk}", "type": "ML", "game_pk": pk,
                          "pick": f"{side} ML", "game": label,
                          "p": round(p, 3), "odds": _odds(p),
                          "why": f"starter edge ({side})"})

        for sp, st in ((hsp, hs), (asp, as_)):
            if st and st.get("k9", 0) >= 9.5 and st.get("k_per_start", 0) >= 6 \
               and not blocked(sp.get("id"), sp.get("fullName")):
                line = max(4.5, round(st["k_per_start"] - 1.5) - 0.5)
                cands.append({"id": f"K{sp.get('id')}", "type": "K", "game_pk": pk,
                              "pick": f'{sp.get("fullName")} over {line} Ks',
                              "game": label, "p": 0.62, "odds": _odds(0.62, VIG_PROPS),
                              "why": f'K/9 {st["k9"]}, avg {st["k_per_start"]:.1f}/start',
                              "player_id": sp.get("id"), "line": line})

    today_teams = {}
    for pk, m in game_meta.items():
        today_teams[m["home"].lower()] = (pk, m["as"], m["pf"])
        today_teams[m["away"].lower()] = (pk, m["hs"], m["pf"])
    for ld in hr_leaders():
        team = (ld.get("team") or {}).get("name", "").lower()
        if team not in today_teams:
            continue
        pk, opp_sp, pf = today_teams[team]
        person = ld.get("person") or {}
        pid, name = person.get("id"), person.get("fullName", "?")
        why_block = blocked(pid, name)
        if why_block:
            excluded.append(f"{name} — {why_block}")
            continue
        form = batter_last7(pid)
        if form["tag"] == "COLD":
            excluded.append(f"{name} — cold last 7 ({form['avg7']})")
            continue
        base = 0.13 + (0.03 if form["tag"] == "HOT" else 0)
        if opp_sp and opp_sp.get("hr9", 0) >= 1.3:
            base += 0.04
        p = max(0.07, min(0.26, base * pf))
        m = game_meta[pk]
        cands.append({"id": f"HR{pid}", "type": "HR", "game_pk": pk,
                      "pick": f"{name} to hit a HR",
                      "game": f'{m["away"]} @ {m["home"]}',
                      "p": round(p, 3), "odds": _odds(p, VIG_PROPS),
                      "why": f'{form["tag"]} l7, opp HR/9 '
                             f'{opp_sp.get("hr9","?")}, park {pf}',
                      "player_id": pid})

    for e in excluded[:15]:
        log_row("EXCLUDED", e)
    return cands, game_meta


def build_totals_candidates(game_meta):
    """TOTALS family pool — NEVER contains a moneyline. Deep model first."""
    cands = []
    for pk, m in game_meta.items():
        if not (m["hs"] and m["as"]):
            continue
        mod = game_run_model(m)
        m["model"] = mod
        label = f'{m["away"]} @ {m["home"]}'
        lam, lam1 = mod["lam_total"], mod["lam_first"]
        why_base = (f'λ={lam} ({mod["form"]}, park {mod["park_runs"]})')

        # --- Game total: pick the model's stronger side of the nearest .5 ---
        line = round(lam * 2) / 2
        line = line + 0.5 if line == int(line) else line
        po = p_over(line, lam)
        if po >= TOTALS_MIN_P:
            cands.append({"id": f"GTO{pk}", "type": "GTO", "game_pk": pk,
                          "pick": f"Over {line} runs", "game": label,
                          "p": round(po, 3), "odds": _odds(po),
                          "line": line, "lam": lam, "why": why_base})
        elif (1 - po) >= TOTALS_MIN_P:
            cands.append({"id": f"GTU{pk}", "type": "GTU", "game_pk": pk,
                          "pick": f"Under {line} runs", "game": label,
                          "p": round(1 - po, 3), "odds": _odds(1 - po),
                          "line": line, "lam": lam, "why": why_base})

        # --- Team totals ---
        for side, lam_s in (("home", mod["lam_home"]), ("away", mod["lam_away"])):
            tname = m[side]
            tl = round(lam_s * 2) / 2
            tl = tl + 0.5 if tl == int(tl) else tl
            pto = p_over(tl, lam_s)
            if pto >= TOTALS_MIN_P:
                cands.append({"id": f"TTO{pk}{side[0]}", "type": "TTO",
                              "game_pk": pk, "pick": f"{tname} over {tl} runs",
                              "game": label, "p": round(pto, 3),
                              "odds": _odds(pto), "line": tl, "lam": lam_s,
                              "side": side, "why": f"λ_{side}={lam_s}"})
            elif (1 - pto) >= TOTALS_MIN_P:
                cands.append({"id": f"TTU{pk}{side[0]}", "type": "TTU",
                              "game_pk": pk, "pick": f"{tname} under {tl} runs",
                              "game": label, "p": round(1 - pto, 3),
                              "odds": _odds(1 - pto), "line": tl, "lam": lam_s,
                              "side": side, "why": f"λ_{side}={lam_s}"})

        # --- First-inning scores ---
        p_nrfi = math.exp(-lam1)                      # P(0 runs in 1st)
        p_f1_o15 = 1 - math.exp(-lam1) * (1 + lam1)   # P(>=2 runs in 1st)
        p_f1_u15 = 1 - p_f1_o15
        if p_nrfi >= 0.58:
            cands.append({"id": f"NR{pk}", "type": "NRFI", "game_pk": pk,
                          "pick": "No run 1st inning", "game": label,
                          "p": round(p_nrfi, 3), "odds": _odds(p_nrfi),
                          "lam": lam1, "why": f"λ1={lam1}, both starters sharp"})
        if (1 - p_nrfi) >= 0.60:
            cands.append({"id": f"YR{pk}", "type": "YRFI", "game_pk": pk,
                          "pick": "Run scores 1st inning", "game": label,
                          "p": round(1 - p_nrfi, 3), "odds": _odds(1 - p_nrfi),
                          "lam": lam1, "why": f"λ1={lam1}, leaky environment"})
        if p_f1_o15 >= 0.20:   # longshot spice leg, big odds, hot parks only
            cands.append({"id": f"F1O{pk}", "type": "F1O", "game_pk": pk,
                          "pick": "Over 1.5 runs 1st inning", "game": label,
                          "p": round(p_f1_o15, 3), "odds": _odds(p_f1_o15, VIG_PROPS),
                          "line": 1.5, "lam": lam1, "why": f"λ1={lam1} (hot env)"})
        if p_f1_u15 >= 0.85:   # cheap glue leg to fill tickets
            cands.append({"id": f"F1U{pk}", "type": "F1U", "game_pk": pk,
                          "pick": "Under 1.5 runs 1st inning", "game": label,
                          "p": round(p_f1_u15, 3), "odds": _odds(p_f1_u15),
                          "line": 1.5, "lam": lam1, "why": f"λ1={lam1}"})
    return cands

# ====================================================================
# CLAUDE — ticket architect (one call per family)
# ====================================================================

def claude_build(cands, family, cap, window, legs_rng, extra_rules):
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        raise RuntimeError("ANTHROPIC_API_KEY missing.")
    pool = [{k: c[k] for k in ("id", "type", "pick", "game", "p", "odds", "why")}
            for c in cands]
    prompt = f"""You are a sharp parlay architect building the {family} family.
Hard rules:
- AT MOST {cap} tickets, {legs_rng[0]}-{legs_rng[1]} legs each
- combined decimal odds (product of legs) in [{window[0]}, {window[1]}]
- max {MAX_LEGS_PER_GAME} legs per game; never contradictory legs
{extra_rules}
- ladder the slate: safer ticket near the low end, longshot near the top
- favor legs whose 'why' shows the strongest model signal

CANDIDATES:
{json.dumps(pool, indent=1)}

Respond ONLY with JSON:
{{"tickets": [{{"name": "<short name>", "leg_ids": ["..."], "rationale": "<one line>"}}]}}"""
    r = requests.post(
        "https://api.anthropic.com/v1/messages",
        headers={"x-api-key": api_key, "anthropic-version": "2023-06-01",
                 "content-type": "application/json"},
        json={"model": CLAUDE_MODEL, "max_tokens": 900,
              "messages": [{"role": "user", "content": prompt}]},
        timeout=45,
    )
    r.raise_for_status()
    text = "".join(b.get("text", "") for b in r.json()["content"])
    return json.loads(text.replace("```json", "").replace("```", "").strip())["tickets"]

# ====================================================================
# EXECUTION ADAPTER — stub layer
# ====================================================================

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

# ====================================================================
# VALIDATION + PLACEMENT (rules enforced here, never trusted to Claude)
# ====================================================================

_CONTRA = {("GTO", "GTU"), ("YRFI", "NRFI"), ("F1O", "NRFI"), ("F1O", "F1U"),
           ("GTU", "F1O"), ("GTU", "TTO")}

def contradictory(a, b):
    t1, t2 = a["type"], b["type"]
    if (t1, t2) in _CONTRA or (t2, t1) in _CONTRA:
        return True
    if {t1, t2} == {"TTO", "TTU"} and a.get("side") == b.get("side"):
        return True
    return False


def validate_and_place(proposals, by_id, tickets, family, cap, window, legs_rng):
    allowed = TOTALS_TYPES if family == "TOTALS" else MAIN_TYPES
    placed = 0
    for tk in proposals[:cap]:
        legs = [by_id[i] for i in tk.get("leg_ids", []) if i in by_id]
        seen_game, clean = {}, []
        for L in legs:
            if L["type"] not in allowed:      # e.g. an ML smuggled into TOTALS
                log_row("REJECT_LEG", f'{L["id"]} not allowed in {family}')
                continue
            pkc = seen_game.setdefault(L["game_pk"], [])
            if len(pkc) >= MAX_LEGS_PER_GAME:
                continue
            if any(contradictory(a, L) for a in pkc):
                continue
            pkc.append(L); clean.append(L)
        if not (legs_rng[0] <= len(clean) <= legs_rng[1]):
            log_row("STAND_DOWN", tk.get("name", "?"), f"{len(clean)} legs"); continue
        combined = round(math.prod(L["odds"] for L in clean), 1)
        if not (window[0] <= combined <= window[1]):
            log_row("STAND_DOWN", tk.get("name", "?"), f"{combined}x off window")
            continue
        ticket = {"id": str(uuid.uuid4())[:8], "family": family,
                  "name": tk.get("name", f"{family[0]}{placed+1}"),
                  "ts": now_iso(), "stake": STAKE, "combined": combined,
                  "potential": round(STAKE * combined, 2),
                  "legs": [{**{k: L[k] for k in ("id", "type", "pick", "game",
                                                 "game_pk", "p", "odds")},
                            **{k: L[k] for k in ("player_id", "line", "lam", "side")
                               if k in L},
                            "status": "PENDING"} for L in clean],
                  "status": "OPEN", "value": STAKE, "peak": STAKE,
                  "rationale": tk.get("rationale", "")}
        ADAPTER.place(ticket)
        tickets.append(ticket)
        placed += 1
        legs_txt = "\n".join(f'  • {L["pick"]} ({L["odds"]}) — {L["game"]}'
                             for L in ticket["legs"])
        tg_send(f'🎟 {family} "{ticket["name"]}" — {combined}x '
                f'(${STAKE:.2f} → ${ticket["potential"]:.2f})\n{legs_txt}\n'
                f'{ticket["rationale"]}')
        print(f'  placed {family} "{ticket["name"]}" {combined}x, {len(clean)} legs')
    return placed

# ====================================================================
# SLATE BUILD
# ====================================================================

def build_slate(tickets):
    games = schedule_today()
    if not games:
        log_row("SLATE", "no games today"); return
    print("Building slate: pitchers, form, parks, run model, txns, ESPN...")
    main_cands, game_meta = build_candidates(games)
    totals_cands = build_totals_candidates(game_meta)

    total_placed = 0
    if len(main_cands) >= LEGS_MIN:
        try:
            props = claude_build(main_cands, "MAIN", MAX_MAIN_TICKETS,
                                 ODDS_WINDOW, (LEGS_MIN, LEGS_MAX),
                                 "- this family is ML + K props + HR props")
            total_placed += validate_and_place(
                props, {c["id"]: c for c in main_cands}, tickets,
                "MAIN", MAX_MAIN_TICKETS, ODDS_WINDOW, (LEGS_MIN, LEGS_MAX))
        except Exception as e:
            log_row("SLATE", f"MAIN claude error {e}")
    if len(totals_cands) >= LEGS_MIN:
        try:
            props = claude_build(
                totals_cands, "TOTALS", MAX_TOTALS_TICKETS,
                ODDS_WINDOW, (LEGS_MIN, LEGS_MAX),
                "- this family is ONLY run totals: game totals, team totals, "
                "1st-inning lines. NEVER include a moneyline.\n"
                "- the 'why' fields carry Poisson λ from the deep run model — "
                "trust the bigger |p - 0.5| signals")
            total_placed += validate_and_place(
                props, {c["id"]: c for c in totals_cands}, tickets,
                "TOTALS", MAX_TOTALS_TICKETS, ODDS_WINDOW, (LEGS_MIN, LEGS_MAX))
        except Exception as e:
            log_row("SLATE", f"TOTALS claude error {e}")

    save_json(TICKETS_FILE, tickets)
    if total_placed == 0:
        tg_send("🎟 Slate built but every ticket stood down.")

# ====================================================================
# CRUNCH-TIME SCANNER — live, innings 5-9, close games only
# ====================================================================

def crunch_scan(tickets, games_by_pk, state):
    today = datetime.now().strftime("%Y-%m-%d")
    if state.get("crunch_date") != today:
        state["crunch_date"], state["crunch_count"] = today, 0
    if state["crunch_count"] >= CRUNCH_MAX_PER_DAY:
        return
    used = {L["game_pk"] for t in tickets if t["status"] == "OPEN"
            and t["family"] == "CRUNCH" for L in t["legs"]}
    legs = []
    for pk, g in games_by_pk.items():
        if pk in used or g["status"]["abstractGameState"] != "Live":
            continue
        ls = g.get("linescore", {}) or {}
        inning = ls.get("currentInning", 0)
        if not (CRUNCH_INNINGS[0] <= inning <= CRUNCH_INNINGS[1]):
            continue
        th = (ls.get("teams", {}).get("home", {}) or {}).get("runs", 0)
        ta = (ls.get("teams", {}).get("away", {}) or {}).get("runs", 0)
        if abs(th - ta) > CRUNCH_MAX_DIFF:
            continue
        home, away = g["teams"]["home"]["team"]["name"], g["teams"]["away"]["team"]["name"]
        leader = home if th > ta else away if ta > th else home  # tie -> home edge
        my, opp = (th, ta) if leader == home else (ta, th)
        p = max(0.03, min(0.97, 0.5 + (my - opp) * 0.08 * (1 + inning / 9)))
        legs.append({"id": f"CR{pk}", "type": "ML", "game_pk": pk,
                     "pick": f"{leader} ML (live)", "game": f"{away} @ {home}",
                     "p": round(p, 3), "odds": _odds(p, 1.06),
                     "why": f"inning {inning}, {my}-{opp}"})
    if len(legs) < CRUNCH_LEGS[0]:
        return
    legs = sorted(legs, key=lambda L: -L["p"])[:CRUNCH_LEGS[1]]
    while len(legs) >= CRUNCH_LEGS[0]:
        combined = round(math.prod(L["odds"] for L in legs), 2)
        if CRUNCH_ODDS[0] <= combined <= CRUNCH_ODDS[1]:
            break
        legs = legs[:-1]   # trim the weakest leg until window fits
    else:
        return
    combined = round(math.prod(L["odds"] for L in legs), 2)
    if not (CRUNCH_ODDS[0] <= combined <= CRUNCH_ODDS[1]):
        log_row("STAND_DOWN", "CRUNCH", f"{combined}x off window"); return
    ticket = {"id": str(uuid.uuid4())[:8], "family": "CRUNCH",
              "name": f"CRUNCH-{state['crunch_count']+1}", "ts": now_iso(),
              "stake": STAKE, "combined": combined,
              "potential": round(STAKE * combined, 2),
              "legs": [{**L, "status": "PENDING"} for L in legs],
              "status": "OPEN", "value": STAKE, "peak": STAKE,
              "rationale": "close late games — leaders parlayed"}
    ADAPTER.place(ticket)
    tickets.append(ticket)
    state["crunch_count"] += 1
    save_json(STATE_FILE, state)
    legs_txt = "\n".join(f'  • {L["pick"]} ({L["odds"]}) — {L["why"]}'
                         for L in legs)
    tg_send(f'⚡ CRUNCH ticket — {combined}x '
            f'(${STAKE:.2f} → ${ticket["potential"]:.2f})\n{legs_txt}')
    print(f"  ⚡ crunch ticket placed {combined}x, {len(legs)} legs")

# ====================================================================
# LIVE LEG UPDATES + TICKET VALUE
# ====================================================================

def _ml_live_prob(my, opp, inning):
    return max(0.03, min(0.97, 0.5 + (my - opp) * 0.08 * (1 + inning / 9)))


def update_leg(L, game, box_cache):
    ls = game.get("linescore", {}) or {}
    state = game["status"]["abstractGameState"]
    inning = ls.get("currentInning", 0)
    th = (ls.get("teams", {}).get("home", {}) or {}).get("runs", 0)
    ta = (ls.get("teams", {}).get("away", {}) or {}).get("runs", 0)
    home_name = game["teams"]["home"]["team"]["name"]
    innings = ls.get("innings", [])
    fi = innings[0] if innings else {}
    first_done = fi.get("home", {}).get("runs") is not None and inning >= 2
    runs_first = ((fi.get("home", {}) or {}).get("runs", 0) or 0) + \
                 ((fi.get("away", {}) or {}).get("runs", 0) or 0) if first_done else None

    t = L["type"]
    if t == "ML":
        team_is_home = home_name in L["pick"]
        if state == "Final":
            L["status"] = "WON" if (th > ta) == team_is_home else "LOST"
        elif state == "Live":
            my, opp = (th, ta) if team_is_home else (ta, th)
            L["p_now"] = _ml_live_prob(my, opp, inning)

    elif t in ("NRFI", "YRFI"):
        if first_done:
            ran = runs_first > 0
            L["status"] = ("WON" if ran else "LOST") if t == "YRFI" \
                          else ("LOST" if ran else "WON")

    elif t in ("F1O", "F1U"):
        if first_done:
            over = runs_first > L["line"]
            L["status"] = ("WON" if over else "LOST") if t == "F1O" \
                          else ("LOST" if over else "WON")

    elif t in ("GTO", "GTU"):
        total = th + ta
        if t == "GTO" and total > L["line"]:
            L["status"] = "WON"
        elif t == "GTU" and total > L["line"]:
            L["status"] = "LOST"
        elif state == "Final":
            L["status"] = "WON" if (t == "GTU") == (total < L["line"]) else "LOST"
        elif state == "Live":
            lam_rem = L.get("lam", 8.8) * max(0.0, (9 - inning) / 9)
            po = p_over(L["line"] - total, lam_rem)
            L["p_now"] = po if t == "GTO" else 1 - po

    elif t in ("TTO", "TTU"):
        runs = th if L.get("side") == "home" else ta
        if t == "TTO" and runs > L["line"]:
            L["status"] = "WON"
        elif t == "TTU" and runs > L["line"]:
            L["status"] = "LOST"
        elif state == "Final":
            L["status"] = "WON" if (t == "TTU") == (runs < L["line"]) else "LOST"
        elif state == "Live":
            lam_rem = L.get("lam", 4.4) * max(0.0, (9 - inning) / 9)
            po = p_over(L["line"] - runs, lam_rem)
            L["p_now"] = po if t == "TTO" else 1 - po

    elif t in ("HR", "K"):
        if state not in ("Live", "Final"):
            return
        pk = game["gamePk"]
        if pk not in box_cache:
            try:
                box_cache[pk] = requests.get(f"{MLB}/game/{pk}/boxscore",
                                             timeout=20).json()
            except Exception:
                return
        stat = None
        for side in ("home", "away"):
            pdata = box_cache[pk]["teams"][side]["players"].get(
                f'ID{L.get("player_id")}')
            if pdata:
                stat = pdata.get("stats", {})
        if not stat:
            return
        if t == "HR":
            hrs = int((stat.get("batting", {}) or {}).get("homeRuns", 0) or 0)
            if hrs > 0:
                L["status"] = "WON"
            elif state == "Final":
                L["status"] = "LOST"
            else:
                L["p_now"] = max(0.01, L["p"] * max(0.0, (9 - inning) / 9))
        else:
            ks = int((stat.get("pitching", {}) or {}).get("strikeOuts", 0) or 0)
            if ks > L["line"]:
                L["status"] = "WON"
            elif state == "Final":
                L["status"] = "LOST"
            else:
                L["p_now"] = max(0.02, min(0.95, L["p"] + 0.06 * (ks - inning * 0.7)))


def ticket_value(t):
    v = t["stake"]
    for L in t["legs"]:
        if L["status"] == "LOST":
            return 0.0
        v *= L["odds"] if L["status"] == "WON" else L.get("p_now", L["p"]) * L["odds"]
    return round(v, 2)


def monitor_tick(tickets, state):
    try:
        games_by_pk = {g["gamePk"]: g for g in schedule_today()}
    except Exception:
        return
    crunch_scan(tickets, games_by_pk, state)

    box_cache = {}
    for t in [t for t in tickets if t["status"] == "OPEN"]:
        for L in t["legs"]:
            if L["status"] == "PENDING" and L["game_pk"] in games_by_pk:
                update_leg(L, games_by_pk[L["game_pk"]], box_cache)

        if any(L["status"] == "LOST" for L in t["legs"]):
            t["status"], t["value"] = "DEAD", 0.0
            log_row("DEAD", t["name"])
            tg_send(f'💀 "{t["name"]}" dead — a leg lost.')
            continue
        if all(L["status"] == "WON" for L in t["legs"]):
            t["status"], t["value"] = "WON_FULL", t["potential"]
            log_row("WON_FULL", t["name"], f'${t["potential"]:.2f}')
            tg_send(f'🚀🚀 "{t["name"]}" HIT IN FULL: ${t["potential"]:.2f} '
                    f'on ${t["stake"]:.2f}')
            continue

        v = ticket_value(t)
        t["value"] = v
        t["peak"] = max(t.get("peak", t["stake"]), v)
        cash = None
        if v >= CASHOUT_MULT * t["stake"]:
            cash = f"hit {v/t['stake']:.1f}x stake"
        elif t["peak"] >= TRAIL_ARM_MULT * t["stake"] and v <= t["peak"] * (1 - TRAIL_PCT):
            cash = f"trailed {TRAIL_PCT:.0%} off peak ${t['peak']:.2f}"
        if cash:
            payout = round(v * CASHOUT_HAIRCUT, 2)
            ADAPTER.cash_out(t, payout)
            t["status"], t["cashed"] = "CASHED", payout
            tg_send(f'💰 RUG PULL "{t["name"]}": cashed ${payout:.2f} ({cash})')
    save_json(TICKETS_FILE, tickets)

# ====================================================================
# KILL SWITCH
# ====================================================================

_tickets_ref = []

def kill(reason="manual"):
    for t in _tickets_ref:
        if t["status"] == "OPEN":
            ADAPTER.cancel(t)
            t["status"], t["value"] = "KILLED", t["stake"]
    save_json(TICKETS_FILE, _tickets_ref)
    log_row("KILL", reason)
    tg_send(f"🔪 KILL SWITCH — all open tickets cancelled ({reason})")
    print(f"🔪 killed ({reason})")


def _sigint(_sig, _frame):
    kill("Ctrl+C")
    sys.exit(0)

# ====================================================================
# TELEGRAM
# ====================================================================

def parlay_report(tickets):
    done = [t for t in tickets if t["status"] in
            ("DEAD", "WON_FULL", "CASHED", "KILLED")]
    if not done:
        return "No finished tickets yet."
    lines = [f"🎟 PARLAY REPORT ({ADAPTER.name})"]
    for fam in ("MAIN", "TOTALS", "CRUNCH"):
        ft = [t for t in done if t.get("family") == fam]
        if not ft:
            continue
        staked = sum(t["stake"] for t in ft)
        ret = sum(t.get("cashed", t["value"]) for t in ft)
        hits = sum(1 for t in ft if t["status"] == "WON_FULL")
        cashes = sum(1 for t in ft if t["status"] == "CASHED")
        lines.append(f"{fam}: {len(ft)} tickets | hits {hits} | "
                     f"rug-pulls {cashes} | ${staked:.2f} → ${ret:.2f} "
                     f"({ret-staked:+.2f})")
    return "\n".join(lines)


def tg_poll(tickets, state):
    tok = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not tok:
        return
    try:
        r = requests.get(f"https://api.telegram.org/bot{tok}/getUpdates",
                         params={"offset": state.get("tg_offset", 0) + 1,
                                 "timeout": 0}, timeout=10).json()
        for u in r.get("result", []):
            state["tg_offset"] = u["update_id"]
            text = (u.get("message", {}) or {}).get("text", "").strip().lower()
            if text == "/kill":
                kill("telegram /kill")
            elif text == "/tickets":
                open_t = [t for t in tickets if t["status"] == "OPEN"]
                if not open_t:
                    tg_send("No open tickets.")
                for t in open_t:
                    legs = "\n".join(
                        f'  {"✅" if L["status"]=="WON" else "⏳"} {L["pick"]}'
                        for L in t["legs"])
                    tg_send(f'🎟 [{t["family"]}] "{t["name"]}" {t["combined"]}x | '
                            f'value ${t["value"]:.2f} (peak ${t["peak"]:.2f})\n{legs}')
            elif text == "/parlay_report":
                tg_send(parlay_report(tickets))
        save_json(STATE_FILE, state)
    except Exception:
        pass

# ====================================================================
# MAIN
# ====================================================================

def main():
    global _tickets_ref
    signal.signal(signal.SIGINT, _sigint)
    tickets = load_json(TICKETS_FILE, [])
    state = load_json(STATE_FILE, {"tg_offset": 0, "built_date": "",
                                   "crunch_date": "", "crunch_count": 0})
    _tickets_ref = tickets
    print(f"Parlay Engine v2 — {ADAPTER.name}\n"
          f"MAIN ≤{MAX_MAIN_TICKETS} ({ODDS_WINDOW[0]}-{ODDS_WINDOW[1]}x) | "
          f"TOTALS ≤{MAX_TOTALS_TICKETS} (no ML, ever) | "
          f"CRUNCH ≤{CRUNCH_MAX_PER_DAY}/day innings {CRUNCH_INNINGS} "
          f"({CRUNCH_ODDS[0]}-{CRUNCH_ODDS[1]}x)\n"
          f"Stake ${STAKE:.2f} | rug pull {CASHOUT_MULT}x or -{TRAIL_PCT:.0%} off peak")
    tg_send(f"🎟 Parlay Engine v2 up ({ADAPTER.name})")

    while True:
        tg_poll(tickets, state)
        today = datetime.now().strftime("%Y-%m-%d")
        if state.get("built_date") != today:
            try:
                games = schedule_today()
                starts = [datetime.fromisoformat(g["gameDate"].replace("Z", "+00:00"))
                          for g in games if g.get("gameDate")]
                if starts:
                    mins = (min(starts) - datetime.now(timezone.utc)
                            ).total_seconds() / 60
                    if mins <= SLATE_BUILD_LEAD_MIN:
                        build_slate(tickets)
                        state["built_date"] = today
                        save_json(STATE_FILE, state)
            except Exception as e:
                print(f"slate error: {e}")
        monitor_tick(tickets, state)
        time.sleep(MONITOR_SECONDS)


if __name__ == "__main__":
    main()
