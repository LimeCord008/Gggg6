"""Small shared helpers: time, logging, JSON state, score distributions, odds.

SCORE DISTRIBUTIONS
-------------------
Poisson assumes variance == mean. Real team scoring is over-dispersed: MLB team
runs have variance around twice the mean, so a Poisson model under-prices the
tails (blowouts and shutouts alike) and over-prices "safe" unders. The negative
binomial adds a dispersion parameter r, giving var = mu + mu^2/r, and collapses
back to Poisson as r -> infinity.

Game totals are the SUM of two team distributions. The sum of two negative
binomials with different means has no closed NB form, so we convolve the two
pmf vectors directly — exact, and cheap at these score ranges.
"""

import csv
import json
import math
import os
from datetime import datetime, timezone

from .config import LOG_FILE, NB_DISPERSION_R, PMF_MAX, VIG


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


# --------------------------------------------------------------------
# Poisson (kept: exact for low-count single periods, and used by tests)
# --------------------------------------------------------------------

def pois_cdf(k, lam):
    if k < 0:
        return 0.0
    return math.exp(-lam) * sum(lam ** i / math.factorial(i)
                                for i in range(int(k) + 1))


def p_over(line, lam):
    """P(X > line) for half-lines, X ~ Poisson(lam)."""
    return 1 - pois_cdf(math.floor(line), lam)


# --------------------------------------------------------------------
# Negative binomial
# --------------------------------------------------------------------

def nb_pmf(k, mu, r=NB_DISPERSION_R):
    """P(X = k) for X ~ NegBinomial with mean mu, var = mu + mu^2/r.

    Uses lgamma so large k stays numerically stable.
    """
    if k < 0 or mu <= 0:
        return 0.0
    if r <= 0:                      # degenerate dispersion -> Poisson
        return math.exp(-mu) * mu ** k / math.factorial(int(k))
    k = int(k)
    log_p = (math.lgamma(k + r) - math.lgamma(r) - math.lgamma(k + 1)
             + r * math.log(r / (r + mu)) + k * math.log(mu / (r + mu)))
    return math.exp(log_p)


def pmf_vector(mu, r=NB_DISPERSION_R, kmax=PMF_MAX):
    """The negative-binomial pmf as a list indexed by score 0..kmax.

    Renormalized so the truncated tail doesn't leak probability mass.
    """
    v = [nb_pmf(k, mu, r) for k in range(kmax + 1)]
    total = sum(v)
    return [x / total for x in v] if total else v


def convolve(a, b):
    """Distribution of the sum of two independent score vectors."""
    out = [0.0] * (len(a) + len(b) - 1)
    for i, pa in enumerate(a):
        if pa == 0.0:
            continue
        for j, pb in enumerate(b):
            out[i + j] += pa * pb
    return out


def p_over_pmf(line, pmf):
    """P(X > line) for a half-line, X described by a pmf vector."""
    first = math.floor(line) + 1
    return sum(pmf[first:]) if first < len(pmf) else 0.0


def p_exactly(k, pmf):
    return pmf[k] if 0 <= k < len(pmf) else 0.0


# --------------------------------------------------------------------
# Normal approximation (high-scoring sports: NFL, NBA)
# --------------------------------------------------------------------

def p_over_normal(line, mu, sigma):
    """P(X > line) for X ~ Normal(mu, sigma).

    Football and basketball scores are high enough that a normal is the
    standard approximation. It does ignore football's key-number lumpiness
    (3 and 7), which matters for spreads far more than for totals.
    """
    if sigma <= 0:
        return 1.0 if mu > line else 0.0
    z = (line - mu) / (sigma * math.sqrt(2))
    return 0.5 * (1 - math.erf(z))


def implied_odds(p, vig=VIG):
    return round(1 / max(0.01, min(0.97, p)) / vig, 2)


def devig_pair(price_a, price_b):
    """Two-way no-vig probability of side A from a pair of decimal prices."""
    ia, ib = 1 / price_a, 1 / price_b
    return ia / (ia + ib)
