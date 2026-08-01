"""Back-compat shim — the engine now lives in the parlay_engine package.

Run `python parlay_engine_v2.py` or `python -m parlay_engine`; see
parlay_engine/__init__.py for the full overview.
"""

from parlay_engine.engine import main

if __name__ == "__main__":
    main()
