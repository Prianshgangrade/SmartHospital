"""Migrate / setup orchestrator LangGraph checkpoint tables (D22): python -m agents.orchestrator.checkpoint_setup."""
from __future__ import annotations

from agents.orchestrator.memory import make_checkpointer
from common.db import create_all, make_engine


def main() -> None:
    eng = make_engine("orchestrator")
    create_all(eng)
    make_checkpointer()


if __name__ == "__main__":
    main()
