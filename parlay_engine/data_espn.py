"""ESPN fetchers: injury names and breaking headlines."""

import requests

from .config import ESPN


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
