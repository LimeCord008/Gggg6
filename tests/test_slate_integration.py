"""End-to-end slate build with the network faked and Claude stubbed.

Exercises the real pipeline: schedule -> build_candidates / build_totals_candidates
-> claude_build (greedy stub) -> validate_and_place, proving the family pools
stay disjoint all the way through.
"""

from tests.fake_network import greedy_claude, install


def _build(engine, monkeypatch):
    install(monkeypatch)
    monkeypatch.setattr(engine, "claude_build", greedy_claude)
    tickets = []
    engine.build_slate(tickets)
    return tickets


def test_slate_places_a_main_ticket(engine, monkeypatch):
    tickets = _build(engine, monkeypatch)
    main = [t for t in tickets if t["family"] == "MAIN"]
    assert main, "expected at least one MAIN ticket from the fixture slate"

    t = main[0]
    assert engine.LEGS_MIN <= len(t["legs"]) <= engine.LEGS_MAX
    assert engine.ODDS_WINDOW[0] <= t["combined"] <= engine.ODDS_WINDOW[1]


def test_families_never_mix_leg_types(engine, monkeypatch):
    tickets = _build(engine, monkeypatch)
    for t in tickets:
        types = {L["type"] for L in t["legs"]}
        if t["family"] == "MAIN":
            assert types <= engine.MAIN_TYPES
        elif t["family"] == "TOTALS":
            assert types <= engine.TOTALS_TYPES
            assert "ML" not in types  # the hard rule, end to end


def test_candidate_pools_are_disjoint(engine, monkeypatch):
    install(monkeypatch)
    games = engine.schedule_today()
    main_cands, game_meta = engine.build_candidates(games)
    totals_cands = engine.build_totals_candidates(game_meta)

    main_types = {c["type"] for c in main_cands}
    totals_types = {c["type"] for c in totals_cands}
    assert main_types <= engine.MAIN_TYPES
    assert totals_types <= engine.TOTALS_TYPES
    assert main_types.isdisjoint(totals_types)
    # the fixture slate is designed to surface every MAIN family member
    assert {"ML", "K", "HR"} <= main_types
