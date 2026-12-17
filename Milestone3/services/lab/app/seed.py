"""Idempotent lab seed: the 40-test reference catalogue (05 section 4.6). Fixture keys `LABTEST_<code>` = test_code
(natural key, same in every environment). Scenario fixtures LAB_K_CRITICAL / LAB_HGB_LOW / LAB_PANEL_NORMAL are created
by tests through the APIs. Run: python -m services.lab.app.seed
"""
from __future__ import annotations

import json

from common.db import create_all, make_engine, make_session_factory, session_scope

from .catalogue import CATALOGUE
from .service import seed_ranges


def seed(session_factory=None) -> dict:
    if session_factory is None:
        eng = make_engine("lab-service")
        create_all(eng)
        session_factory = make_session_factory(eng)
    with session_scope(session_factory) as s:
        seed_ranges(s)
    return {f"LABTEST_{row[0]}": row[0] for row in CATALOGUE}


if __name__ == "__main__":
    print(json.dumps(seed())[:200])
