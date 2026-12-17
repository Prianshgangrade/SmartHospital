"""Structure checks of the monitoring pack: valid JSON, 13 alerts, 6 workbooks, query header lines, runbook headings, metric names."""
import json
import re
from pathlib import Path

M = Path(__file__).resolve().parents[1]


def test_OBS_pack_files_valid():
    for f in M.rglob("*.json"):
        json.loads(f.read_text(encoding="utf-8"))
    assert len(list((M / "workbooks").glob("0?-*.json"))) == 6
    assert len(list((M / "alerts").glob("alr-*.json"))) == 13
    assert len(json.loads((M / "slo.json").read_text())) == 9
    assert len(json.loads((M / "availability.json").read_text())["tests"]) == 2


def test_OBS_queries_and_runbook():
    pack = json.loads((M / "queries" / "pack.json").read_text())
    assert len(pack) >= 14                       # 6 reference + at least 8 own
    for q in pack:
        lines = (M / "queries" / q["file"]).read_text().splitlines()
        assert lines[0].startswith("let range = ") and lines[1].startswith("let svc = dynamic(")
    rb = (M / "runbook.md").read_text()
    for a in sorted((M / "alerts").glob("alr-*.json")):
        d = json.loads(a.read_text())
        assert f"## {d['id']} {d['name']}" in rb
        assert d["runbook"].endswith(f"#{d['id'].lower()}-{d['name']}")
    for label in ("**Meaning:**", "**Confirm:**", "**Mitigate:**", "**Escalate:**"):
        assert rb.count(label) == 13


def test_OBS_metric_names_match_code():
    from common import metrics
    names = set(re.findall(r"'(sh\.[a-z_.]+)'", "".join(p.read_text() for p in (M / "queries").glob("*.kql"))))
    known = {s.name for s in metrics._SPECS}
    assert names - known == set()
