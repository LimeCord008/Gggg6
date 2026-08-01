"""Per-sport adapters. Everything sport-specific lives behind SportAdapter."""

from ..config import ENABLED_SPORTS

_REGISTRY = {}


def register(adapter):
    _REGISTRY[adapter.key] = adapter
    return adapter


def get_adapter(key):
    if not _REGISTRY:
        _load_all()
    if key not in _REGISTRY:
        raise KeyError(f"unknown sport {key!r}; known: {sorted(_REGISTRY)}")
    return _REGISTRY[key]


def all_adapters():
    if not _REGISTRY:
        _load_all()
    return dict(_REGISTRY)


def enabled_adapters():
    return [get_adapter(k) for k in ENABLED_SPORTS]


def _load_all():
    from . import mlb, nba, nfl, nhl        # noqa: F401  (import registers them)
