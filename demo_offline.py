"""Run a full slate build with NO network access.

The real engine needs live MLB/ESPN data + an Anthropic key. This script swaps
the HTTP layer for fixture-backed fakes (tests/fake_network.py) and stubs the
Claude architect with a deterministic greedy builder, so you can watch the whole
pipeline place tickets locally:

    python demo_offline.py

It writes its tickets/log/state to a throwaway temp dir, leaving the repo clean.
"""

import os
import tempfile

import parlay_engine_v2 as eng
from tests.fake_network import greedy_claude, install_no_mp


def main():
    tmp = tempfile.mkdtemp(prefix="parlay_demo_")
    eng.TICKETS_FILE = os.path.join(tmp, "tickets.json")
    eng.LOG_FILE = os.path.join(tmp, "log.csv")
    eng.STATE_FILE = os.path.join(tmp, "state.json")

    install_no_mp()                      # fixture-backed MLB/ESPN
    eng.claude_build = greedy_claude     # deterministic stand-in for Claude

    print("=== OFFLINE SLATE BUILD (fixtures, no network) ===")
    tickets = []
    eng.build_slate(tickets)

    print("\n=== PLACED TICKETS ===")
    if not tickets:
        print("(none — every family stood down)")
    for t in tickets:
        print(f'\n[{t["family"]}] "{t["name"]}"  {t["combined"]}x  '
              f'(${t["stake"]:.2f} -> ${t["potential"]:.2f})')
        for L in t["legs"]:
            print(f'   - {L["pick"]:<32} {L["odds"]:>6}x   {L["game"]}')

    fams = {t["family"] for t in tickets}
    print("\n=== NOTES ===")
    print(f"families placed: {sorted(fams) or 'none'}")
    print("TOTALS typically stands down here: its safe favorites can't multiply")
    print("up to the 10x ODDS_WINDOW floor — a real property of the config, not a bug.")
    print(f"\nartifacts written under: {tmp}")


if __name__ == "__main__":
    main()
