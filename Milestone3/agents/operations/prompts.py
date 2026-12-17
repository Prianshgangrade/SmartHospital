"""Tiny prompt loader (agents/<name>/prompts/<name>_<version>.yaml)."""
from __future__ import annotations

from pathlib import Path

import yaml

_DIR = Path(__file__).parent / "prompts"


def load_step(version: str, skill: str, step: str) -> dict:
    d = yaml.safe_load((_DIR / f"operations_{version}.yaml").read_text(encoding="utf-8"))
    return d["skills"][skill]["steps"][step]
