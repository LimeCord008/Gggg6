"""Claude ticket architect — one call per family; rules re-validated after."""

import json
import os

import requests

from .config import CLAUDE_MODEL, MAX_LEGS_PER_GAME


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
