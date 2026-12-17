"""Scan a log file or directory for synthetic PII (fixture values of 05 section 7) and exit non-zero on a hit.

  python tools/telemetry_privacy_check.py <path> [<path> ...] [--extra TERM ...]

Terms: the 5 canary names/phones/notes of 05 section 7.2, the duplicate-check fixture (Meera Iyer + phone),
the SMS-failure fixture phone, plus values of data/canaries.json when that file exists. Matching is case-insensitive;
phones are also matched as bare digits. Only file:line:term is printed - never the log line itself.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAMES = ["Zorbin Quillfeather", "Marnie Oddspruce", "Tavish Brambleton", "Ilsa Moonwhistle", "Quentin Dapplegrey", "Meera Iyer"]
PHONES = [f"+91 90000 7000{i}" for i in range(1, 6)] + ["+91 90000 12345", "+91 90000 10000"]
NOTES = ["canary note alpha 7731", "canary note bravo 7732", "canary note charlie 7733", "canary note delta 7734",
         "canary note echo 7735"]
SKIP_SUFFIX = {".db", ".pyc", ".png", ".jpg", ".zip", ".pdf", ".sqlite", ".wal", ".shm"}


def terms(extra: list[str] | None = None) -> list[str]:
    out = list(NAMES + PHONES + NOTES + (extra or []))
    f = ROOT / "data" / "canaries.json"
    if f.exists():
        try:
            def walk(v):
                if isinstance(v, str):
                    out.append(v)
                elif isinstance(v, dict):
                    [walk(x) for x in v.values()]
                elif isinstance(v, list):
                    [walk(x) for x in v]
            walk(json.loads(f.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass
    seen, res = set(), []
    for t in out:
        t = t.strip()
        if len(t) >= 6 and t.lower() not in seen:
            seen.add(t.lower())
            res.append(t)
    return res


def _variants(term: str) -> list[str]:
    v = [term.lower()]
    digits = re.sub(r"\D", "", term)
    if term.startswith("+") and len(digits) >= 10:
        v += [digits, digits[-10:], digits[-10:-5] + " " + digits[-5:]]
    return v


def files_under(paths: list[Path]):
    for p in paths:
        if p.is_file():
            yield p
        elif p.is_dir():
            for f in sorted(p.rglob("*")):
                if f.is_file() and f.suffix.lower() not in SKIP_SUFFIX:
                    yield f


def scan(paths: list[Path], extra: list[str] | None = None) -> list[tuple[str, int, str]]:
    """Return [(file, line_no, term)] for every hit (the term is the fixture term, not the log text)."""
    tv = [(t, _variants(t)) for t in terms(extra)]
    hits: list[tuple[str, int, str]] = []
    for f in files_under(paths):
        try:
            text = f.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for n, line in enumerate(text.splitlines(), 1):
            low = line.lower()
            for term, vs in tv:
                if any(v in low for v in vs):
                    hits.append((str(f), n, term))
    return hits


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("paths", nargs="+")
    ap.add_argument("--extra", nargs="*", default=[])
    a = ap.parse_args(argv)
    hits = scan([Path(p) for p in a.paths], a.extra)
    for f, n, t in hits:
        print(f"HIT {f}:{n}: matches fixture term '{t}'")
    n_files = sum(1 for _ in files_under([Path(p) for p in a.paths]))
    print(f"scanned {n_files} file(s), {len(hits)} hit(s)")
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main())
