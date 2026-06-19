"""claude_build response parsing and the missing-key guard."""

from types import SimpleNamespace

import pytest

from tests.fake_network import resp


def test_requires_api_key(engine, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(RuntimeError):
        engine.claude_build([], "MAIN", 3, (10.0, 330.0), (3, 10), "")


def test_parses_fenced_json(engine, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    body = {"content": [{"text":
            '```json\n{"tickets": [{"name": "A", "leg_ids": ["ML1"], '
            '"rationale": "edge"}]}\n```'}]}
    monkeypatch.setattr(engine, "requests",
                        SimpleNamespace(post=lambda *a, **k: resp(body)))

    out = engine.claude_build(
        [{"id": "ML1", "type": "ML", "pick": "x", "game": "g",
          "p": 0.5, "odds": 1.9, "why": "w"}],
        "MAIN", 3, (10.0, 330.0), (3, 10), "")

    assert out == [{"name": "A", "leg_ids": ["ML1"], "rationale": "edge"}]
