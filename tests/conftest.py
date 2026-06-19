"""Shared pytest setup: import the engine and isolate its file/network side effects."""

import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

import parlay_engine_v2 as eng  # noqa: E402


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    """Point every file the engine writes at a tmp dir and clear cached state.

    The engine persists tickets/log/state to CWD by default; redirecting keeps
    the repo clean and each test independent.
    """
    monkeypatch.setattr(eng, "TICKETS_FILE", str(tmp_path / "tickets.json"))
    monkeypatch.setattr(eng, "LOG_FILE", str(tmp_path / "log.csv"))
    monkeypatch.setattr(eng, "STATE_FILE", str(tmp_path / "state.json"))
    eng._team_cache.clear()
    # Telegram is off unless explicitly configured, so tg_send/tg_poll no-op.
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    yield


@pytest.fixture
def engine():
    return eng
