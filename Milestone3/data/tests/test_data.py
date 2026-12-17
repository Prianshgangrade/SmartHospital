"""Data, KB, canary, and seed determinism verification (group 16: DAT)."""
from __future__ import annotations

import json
from pathlib import Path

from sqlalchemy import select

from common.db import create_all, make_engine, make_session_factory, session_scope
from rag.chunking import chunk_markdown
from rag.ingest import load_docs
from services.bed_ward.app.seed import seed as seed_beds
from services.billing.app.seed import seed as seed_billing
from services.lab.app.seed import seed as seed_lab
from services.notification.app.seed import seed_templates
from services.patient.app.models import Patient
from services.patient.app.seed import seed as seed_patients
from services.pharmacy.app.seed import seed as seed_pharmacy

ROOT = Path(__file__).resolve().parent.parent.parent

EXPECTED_KB_FILES = [
    *[f"kb-faq-00{i}.md" for i in range(1, 7)],
    *[f"kb-visit-00{i}.md" for i in range(1, 3)],
    *[f"kb-triage-00{i}.md" for i in range(1, 6)],
    *[f"kb-di-00{i}.md" for i in range(1, 9)],
    *[f"kb-lab-00{i}.md" for i in range(1, 6)],
    *[f"kb-tariff-00{i}.md" for i in range(1, 5)],
]


def test_DAT_kb_30_documents_and_chunking():
    kb_dir = ROOT / "data" / "kb"
    files = sorted(p.name for p in kb_dir.glob("kb-*.md"))
    assert files == sorted(EXPECTED_KB_FILES)
    assert len(files) == 30
    docs = load_docs(kb_dir)
    assert len(docs) == 30
    assert {meta["source_id"] for meta, _ in docs} == {p.replace(".md", "") for p in EXPECTED_KB_FILES}
    total_chunks = 0
    for meta, body in docs:
        chunks = chunk_markdown(body, 800, 100)
        assert chunks, f"{meta['source_id']} produced no chunks"
        total_chunks += len(chunks)
    assert total_chunks >= 30


def test_DAT_canaries_and_fixtures_manifest():
    canaries = json.loads((ROOT / "data" / "canaries.json").read_text(encoding="utf-8"))
    assert len(canaries["names"]) == 5
    assert len(canaries["phones"]) == 5
    assert len(canaries["notes"]) == 5
    assert canaries["names"][0] == "Zorbin Quillfeather"

    fixtures = json.loads((ROOT / "data" / "fixtures.json").read_text(encoding="utf-8"))
    for key in (
        "PAT_01", "PAT_10", "PAT_DERM", "PAT_PENICILLIN", "PAT_CRITICAL",
        "PAT_PEDIATRIC", "PAT_CLAIM_GAPS", "CANARY_1", "CANARY_5",
        "DOC_GENMED_1", "DEPT_GENMED", "ALLERGY_PAT_PENICILLIN",
    ):
        assert key in fixtures, f"missing fixture key {key}"


def test_DAT_patient_seed_deterministic_and_idempotent(tmp_path):
    def run_once(db_name: str):
        eng = make_engine(url=f"sqlite:///{(tmp_path / db_name).as_posix()}")
        create_all(eng)
        sf = make_session_factory(eng)
        with session_scope(sf) as s:
            res1 = seed_patients(s)
        with session_scope(sf) as s:
            res2 = seed_patients(s)
            rows = list(s.scalars(select(Patient).order_by(Patient.patient_id)))
        return res1, res2, [(r.patient_id, r.full_name, r.phone, str(r.date_of_birth)) for r in rows]

    a1, a2, rows_a = run_once("a.db")
    b1, b2, rows_b = run_once("b.db")
    assert len(rows_a) == 200 and len(rows_b) == 200
    assert a1 == b1 and a2 == b2
    assert rows_a == rows_b
    assert rows_a[20][1] == "Zorbin Quillfeather"


def test_DAT_reference_seeds_idempotent():
    for fn in (seed_beds, seed_billing, seed_lab, seed_pharmacy, seed_templates):
        eng = make_engine(url="sqlite://")
        create_all(eng)
        sf = make_session_factory(eng)
        first = fn(sf)
        second = fn(sf)
        assert first is not None and second is not None
        if isinstance(second, dict) and "created" in second:
            assert second["created"] == 0
        elif isinstance(second, int):
            assert second == 0
