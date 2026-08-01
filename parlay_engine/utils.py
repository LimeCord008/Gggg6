"""Small shared helpers: time, logging, JSON state, Poisson math, odds."""

import csv
import json
import math
import os
from datetime import datetime, timezone

from .config import LOG_FILE, VIG


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def log_row(event, detail, value=""):
    new = not os.path.exists(LOG_FILE)
    with open(LOG_FILE, "a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["ts", "event", "detail", "value"])
        w.writerow([now_iso(), event, detail, value])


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


def implied_odds(p, vig=VIG):
    return round(1 / max(0.01, min(0.97, p)) / vig, 2)
