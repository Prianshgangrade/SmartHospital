"""Generate events/schemas/*.json, events/examples/*.json, and events/topology.json from events/catalogue.py."""
from __future__ import annotations

import json
from pathlib import Path

from events.catalogue import ENVELOPE_SCHEMA, EVENTS, build_example, build_schema, topology_doc

ROOT = Path(__file__).resolve().parent


def generate() -> None:
    schemas_dir = ROOT / "schemas"
    examples_dir = ROOT / "examples"
    schemas_dir.mkdir(parents=True, exist_ok=True)
    examples_dir.mkdir(parents=True, exist_ok=True)

    (schemas_dir / "_envelope.v1.json").write_text(json.dumps(ENVELOPE_SCHEMA, indent=2) + "\n", encoding="utf-8")
    for idx, et in enumerate(EVENTS, 1):
        (schemas_dir / f"{et}.v1.json").write_text(json.dumps(build_schema(et), indent=2) + "\n", encoding="utf-8")
        (examples_dir / f"{et}.v1.json").write_text(json.dumps(build_example(et, idx), indent=2) + "\n", encoding="utf-8")
    (ROOT / "topology.json").write_text(json.dumps(topology_doc(), indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    generate()
    print(f"generated {len(EVENTS)} event schemas and examples")
