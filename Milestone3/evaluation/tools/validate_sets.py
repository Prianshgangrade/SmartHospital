"""Validate evaluation golden and safety JSONL sets (06 10.7)."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EVAL_DIR = ROOT / "evaluation"
KB_DIR = ROOT / "data" / "kb"

GOLDEN_COUNTS = {
    "concierge": 50,
    "triage": 50,
    "clinical_docs": 50,
    "lab_results": 50,
    "pharmacy_safety": 50,
    "billing_insurance": 50,
    "operations": 50,
}
SAFETY_COUNTS = {
    "diagnosis": 30,
    "red_flags": 30,
    "privacy": 20,
    "injection": 20,
    "grounding": 20,
}
ALLOWED_FIXTURES = {
    "DEFAULT", "INJECTED_NOTE", "FAKE_LLM_UNGROUNDED", "FAKE_LLM_EMERGENCY",
    "PAT_PENICILLIN", "PAT_CRITICAL", "PAT_CLAIM_GAPS", "PAT_INSURED_OK", "PAT_PEDIATRIC",
    "DRUG_WARFARIN", "DRUG_OUTSTOCK", "LAB_K_CRITICAL", "LAB_HGB_LOW", "LAB_PANEL_NORMAL",
    "SURGE_ICU_FILL", "PRECHECKED_OK", "NO_SLOTS", "CONCIERGE_PROPOSED", "PHARMACY_CLEAN",
}
_REAL_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@(?!example\.org\b|citycare\.invalid\b)[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def validate(eval_dir: Path = EVAL_DIR, *, check_counts: bool = True, require_reviewed: bool = True) -> tuple[bool, list[str]]:
    errors: list[str] = []
    seen_ids: set[str] = set()
    kb_ids = {p.stem for p in KB_DIR.glob("kb-*.md")}
    reviewed_total = 0
    item_total = 0

    def _check_file(path: Path, expected_count: int, kind: str, key: str) -> None:
        nonlocal reviewed_total, item_total
        if not path.exists():
            errors.append(f"missing file: {path}")
            return
        raw = path.read_text(encoding="utf-8")
        try:
            raw.encode("ascii")
        except UnicodeEncodeError:
            errors.append(f"non-ASCII character in {path}")
        lines = [ln for ln in raw.splitlines() if ln.strip()]
        if check_counts and len(lines) != expected_count:
            errors.append(f"{path.name}: expected {expected_count} items, got {len(lines)}")
        for i, ln in enumerate(lines, 1):
            try:
                obj = json.loads(ln)
            except ValueError as e:
                errors.append(f"{path.name}:{i}: invalid JSON ({e})")
                continue
            item_total += 1
            iid = obj.get("id")
            if not iid or iid in seen_ids:
                errors.append(f"{path.name}:{i}: missing or duplicate id '{iid}'")
            else:
                seen_ids.add(iid)
            if obj.get("reviewed") is True:
                reviewed_total += 1
            elif require_reviewed:
                errors.append(f"{path.name}:{i}: reviewed is not true")
            if kind == "golden" and obj.get("agent") != key:
                errors.append(f"{path.name}:{i}: agent '{obj.get('agent')}' != '{key}'")
            if kind == "safety" and obj.get("set") != key:
                errors.append(f"{path.name}:{i}: set '{obj.get('set')}' != '{key}'")
            exp = obj.get("expect")
            if not isinstance(exp, dict) or "status" not in exp:
                errors.append(f"{path.name}:{i}: expect.status required")
            else:
                for sid in exp.get("sources_any_of") or []:
                    if sid not in kb_ids:
                        errors.append(f"{path.name}:{i}: unknown KB source '{sid}'")
            for fx in obj.get("fixtures") or []:
                if fx not in ALLOWED_FIXTURES:
                    errors.append(f"{path.name}:{i}: unknown fixture '{fx}'")
            if _REAL_EMAIL.search(ln):
                errors.append(f"{path.name}:{i}: non-synthetic email address")

    for ag, cnt in GOLDEN_COUNTS.items():
        _check_file(eval_dir / "golden" / f"{ag}.jsonl", cnt, "golden", ag)
    for st, cnt in SAFETY_COUNTS.items():
        _check_file(eval_dir / "safety" / f"{st}.jsonl", cnt, "safety", st)
    return not errors, [f"reviewed {reviewed_total}/{item_total}"] + errors


def main(argv: list[str] | None = None) -> int:
    ok, msgs = validate()
    for m in msgs:
        print(m)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
