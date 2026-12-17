import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from common.db import Outbox
from common.events import build_envelope
from common.testing import auth_headers, make_test_app
from services.billing.app import clients, logic
from services.billing.app.api import router
from services.billing.app.consumers import make_consumer
from services.billing.app.seed import seed

BO = lambda: auth_headers("billing_officer")  # noqa: E731
INS = {"provider": "SynthCare", "policy_number": "POL-10000015", "valid_to": "2027-12-31"}


@pytest.fixture
def ctx(monkeypatch):
    monkeypatch.setattr(clients, "get_insurance", lambda pid: INS)
    cons = make_consumer()
    app = make_test_app("billing-service", [router], [cons])
    seed(app.state.session_factory)
    return TestClient(app), app, cons


def publish(app, cons, topic, etype, data, pid="P-1"):
    env = build_envelope(etype, data, producer="x-service", patient_ref="p_0123456789ab")
    app.state.bus.publish(topic, env)
    cons.poll_once()
    return env


def events(app):
    with app.state.session_factory() as s:
        return [(o.event_type, json.loads(o.payload_json)) for o in s.scalars(select(Outbox).order_by(Outbox.id))]


def test_tariff_list_and_upsert(ctx):
    c, *_ = ctx
    r = c.get("/v1/tariff?page_size=100", headers=BO()).json()
    assert r["total"] == 40
    r = c.put("/v1/tariff/PROC-NEW", json={"description": "New proc", "category": "procedure", "unit_price": "125.50"},
              headers=BO())
    assert r.status_code == 200 and r.json()["unit_price"] == "125.50" and r.json()["active"] is True
    assert c.put("/v1/tariff/PROC-NEW", json={"description": "x", "category": "bogus", "unit_price": "1"},
                 headers=BO()).status_code == 400
    assert c.put("/v1/tariff/PROC-NEW", json={"description": "x", "category": "lab", "unit_price": "1"},
                 headers=auth_headers("doctor")).status_code == 403


def test_charges_from_events_idempotent(ctx):
    c, app, cons = ctx
    env = publish(app, cons, "emr-events", "EncounterClosed",
                  {"encounter_id": "E-9", "patient_id": "P-9", "doctor_id": "D-1", "encounter_type": "opd",
                   "services": [{"service_code": "CONS-DERM", "quantity": 1}], "closed_at": "2026-12-17T10:00:00Z"})
    publish(app, cons, "lab-events", "LabResultReady",
            {"result_ref": "RS-1", "order_id": "LO-1", "encounter_id": "E-9", "patient_id": "P-9", "doctor_id": "D-1",
             "tests": ["HGB", "ZZZ"], "abnormal": False, "abnormal_tests": [], "critical": False,
             "entered_at": "2026-12-17T10:00:00Z"})
    publish(app, cons, "pharmacy-events", "MedicationDispensed",
            {"dispense_id": "DSP-1", "prescription_id": "RX-1", "encounter_id": "E-9", "patient_id": "P-9",
             "items": [{"drug_id": "DRG-X", "quantity": 3, "unit_price_minor": 1000}], "complete": True})
    app.state.bus.publish("emr-events", env)  # redelivery
    cons.poll_once()
    r = c.get("/v1/charges?encounter_id=E-9", headers=BO()).json()
    codes = sorted(i["tariff_code"] for i in r["items"])
    assert codes == ["CONS-DERM", "DRG-X", "LAB-GENERIC", "LAB-HGB"]
    med = [i for i in r["items"] if i["tariff_code"] == "DRG-X"][0]
    assert med["amount"] == "30.00" and med["category"] == "medicine" and med["status"] == "pending"
    assert c.get("/v1/charges", headers=BO()).status_code == 400  # one filter required


def test_manual_charge_void_and_invoice_totals_reconcile(ctx):
    """Acceptance: invoice total equals the sum of its lines."""
    c, app, cons = ctx
    h = BO()
    ids = []
    for code, qty in (("CONS-GENMED", 1), ("LAB-HGB", 2), ("PROC-ECG", 3)):
        r = c.post("/v1/charges", json={"patient_id": "P-5", "tariff_code": code, "quantity": qty,
                                        "encounter_id": "E-5"}, headers=h)
        assert r.status_code == 201 and r.json()["source"] == "manual"
        ids.append(r.json()["charge_id"])
    assert c.post("/v1/charges", json={"patient_id": "P-5", "tariff_code": "NOPE"}, headers=h).status_code == 404
    extra = c.post("/v1/charges", json={"patient_id": "P-5", "tariff_code": "PROC-DRESSING", "encounter_id": "E-5"},
                   headers=h).json()["charge_id"]
    assert c.post(f"/v1/charges/{extra}/void", json={"reason": "entered in error"}, headers=h).json()["status"] == "void"
    assert c.post(f"/v1/charges/{extra}/void", json={"reason": "again"}, headers=h).status_code == 409
    r = c.post("/v1/invoices", json={"patient_id": "P-5", "type": "opd", "encounter_id": "E-5"}, headers=h)
    assert r.status_code == 201
    inv = r.json()
    assert len(inv["lines"]) == 3 and inv["status"] == "issued" and inv["pdf_available"] is True
    lines_sum = sum(logic.parse_money(ln["line_total"]) for ln in inv["lines"])
    assert lines_sum == logic.parse_money(inv["total"]) == logic.parse_money(inv["subtotal"]) == 30000 + 40000 + 90000
    assert inv["balance"] == inv["total"] and inv["paid_total"] == "0.00"
    assert all(ln["line_total"] == f"{int(ln['quantity']) * float(ln['unit_price']):.2f}" for ln in inv["lines"])
    charges = c.get(f"/v1/charges?invoice_id={inv['invoice_id']}", headers=h).json()
    assert charges["total"] == 3 and {i["status"] for i in charges["items"]} == {"invoiced"}
    # nothing pending now
    r = c.post("/v1/invoices", json={"patient_id": "P-5", "type": "opd", "encounter_id": "E-5"}, headers=h)
    assert r.status_code == 422 and r.json()["error"]["code"] == "RULE_VIOLATION"
    ev = [e for t, e in events(app) if t == "InvoiceGenerated" and e["data"]["invoice_id"] == inv["invoice_id"]][0]["data"]
    assert ev["amount_minor"] == 160000 and ev["invoice_type"] == "opd" and ev["line_count"] == 3
    got = c.get(f"/v1/invoices/{inv['invoice_id']}", headers=h).json()
    assert got == inv
    lst = c.get("/v1/invoices?patient_id=P-5", headers=h).json()
    assert lst["total"] == 1 and "lines" not in lst["items"][0]
    pdf = c.get(f"/v1/invoices/{inv['invoice_id']}/pdf", headers=h)
    assert pdf.status_code == 200 and pdf.headers["content-type"] == "application/pdf" and pdf.content.startswith(b"%PDF")
    assert c.get("/v1/invoices/INV-NOPE", headers=h).status_code == 404
    # patient scope
    assert c.get(f"/v1/invoices/{inv['invoice_id']}", headers=auth_headers("patient", "P-OTHER")).status_code == 403
    assert c.get(f"/v1/invoices/{inv['invoice_id']}", headers=auth_headers("patient", "P-5")).status_code == 200


def test_payments_flow(ctx):
    c, app, cons = ctx
    h = BO()
    c.post("/v1/charges", json={"patient_id": "P-6", "tariff_code": "CONS-CARD", "encounter_id": "E-6"}, headers=h)
    inv = c.post("/v1/invoices", json={"patient_id": "P-6", "type": "opd", "encounter_id": "E-6"}, headers=h).json()
    assert inv["total"] == "800.00"
    hk = {**h, "Idempotency-Key": "pay-1"}
    assert c.post("/v1/payments", json={"invoice_id": inv["invoice_id"], "amount": "300.00", "method": "card"},
                  headers=h).status_code == 400  # key required
    r = c.post("/v1/payments", json={"invoice_id": inv["invoice_id"], "amount": "300.00", "method": "card"}, headers=hk)
    assert r.status_code == 201 and r.json()["amount"] == "300.00"
    r2 = c.post("/v1/payments", json={"invoice_id": inv["invoice_id"], "amount": "300.00", "method": "card"}, headers=hk)
    assert r2.headers["Idempotent-Replay"] == "true" and r2.json() == r.json()
    assert c.post("/v1/payments", json={"invoice_id": inv["invoice_id"], "amount": "400.00", "method": "cash"},
                  headers=hk).status_code == 422  # same key, different body
    got = c.get(f"/v1/invoices/{inv['invoice_id']}", headers=h).json()
    assert got["status"] == "partially_paid" and got["balance"] == "500.00"
    over = c.post("/v1/payments", json={"invoice_id": inv["invoice_id"], "amount": "500.01", "method": "cash"},
                  headers={**h, "Idempotency-Key": "pay-2"})
    assert over.status_code == 422
    ok = c.post("/v1/payments", json={"invoice_id": inv["invoice_id"], "amount": "500", "method": "upi"},
                headers={**h, "Idempotency-Key": "pay-3"})
    assert ok.status_code == 201
    assert c.get(f"/v1/invoices/{inv['invoice_id']}", headers=h).json()["status"] == "paid"
    again = c.post("/v1/payments", json={"invoice_id": inv["invoice_id"], "amount": "1", "method": "upi"},
                   headers={**h, "Idempotency-Key": "pay-4"})
    assert again.status_code == 409 and again.json()["error"]["code"] == "INVALID_STATE"
    pays = c.get(f"/v1/invoices/{inv['invoice_id']}/payments", headers=h).json()["items"]
    assert len(pays) == 2
    evs = [e for t, e in events(app) if t == "PaymentReceived"]
    assert [e["data"]["invoice_status"] for e in evs] == ["partially_paid", "paid"]
    assert evs[-1]["data"]["balance_minor"] == 0


def test_ipd_saga_auto_invoice_and_cancel_compensation(ctx):
    c, app, cons = ctx
    h = BO()
    base = {"admission_id": "ADM-7", "patient_id": "P-7", "ward_id": "W-1", "bed_id": "B-1", "ward_type": "icu"}
    publish(app, cons, "bed-ward-events", "PatientAdmitted", {**base, "admitted_at": "2026-12-19T03:10:00Z"})
    publish(app, cons, "pharmacy-events", "MedicationDispensed",
            {"dispense_id": "DSP-7", "prescription_id": "RX-7", "encounter_id": "E-7", "admission_id": "ADM-7",
             "patient_id": "P-7", "items": [{"drug_id": "DRG-Q", "quantity": 2, "unit_price_minor": 500}],
             "complete": True})
    # manual ipd invoice before discharge -> 409
    assert c.post("/v1/invoices", json={"patient_id": "P-7", "type": "ipd", "admission_id": "ADM-7"},
                  headers=h).status_code == 409
    publish(app, cons, "bed-ward-events", "PatientDischarged",
            {**base, "admitted_at": "2026-12-19T03:10:00Z", "discharged_at": "2026-12-21T09:00:00Z",
             "stays": [{"ward_id": "W-1", "ward_type": "icu", "from": "2026-12-19T03:10:00Z",
                        "to": "2026-12-21T09:00:00Z"}]})
    inv = c.get("/v1/invoices?patient_id=P-7&type=ipd", headers=h).json()["items"][0]
    assert inv["admission_id"] == "ADM-7" and inv["issued_by_sub"] == "svc:billing-service"
    full = c.get(f"/v1/invoices/{inv['invoice_id']}", headers=h).json()
    stay = [ln for ln in full["lines"] if ln["tariff_code"] == "BED-ICU"][0]
    assert stay["quantity"] == 3 and stay["line_total"] == "24000.00"  # ceil(54h / 24h) = 3 days x 8000.00
    assert logic.parse_money(full["total"]) == 2400000 + 1000
    ev = [e for t, e in events(app) if t == "InvoiceGenerated" and e["data"]["invoice_id"] == inv["invoice_id"]][0]
    assert ev["data"]["invoice_type"] == "ipd" and ev["correlation_id"] == "c-adm-ADM-7"
    # cancellation compensation on another admission, incl. a late event for the cancelled admission
    b2 = {"admission_id": "ADM-8", "patient_id": "P-8", "ward_id": "W-1", "bed_id": "B-2", "ward_type": "general"}
    publish(app, cons, "bed-ward-events", "PatientAdmitted", {**b2, "admitted_at": "2026-12-19T03:10:00Z"})
    publish(app, cons, "pharmacy-events", "MedicationDispensed",
            {"dispense_id": "DSP-8", "prescription_id": "RX-8", "encounter_id": "E-8", "admission_id": "ADM-8",
             "patient_id": "P-8", "items": [{"drug_id": "DRG-Q", "quantity": 1, "unit_price_minor": 500}],
             "complete": True})
    publish(app, cons, "bed-ward-events", "AdmissionCancelled",
            {**b2, "reason_code": "entered_in_error", "cancelled_at": "2026-12-19T03:40:00Z"})
    publish(app, cons, "pharmacy-events", "MedicationDispensed",
            {"dispense_id": "DSP-9", "prescription_id": "RX-9", "encounter_id": "E-8", "admission_id": "ADM-8",
             "patient_id": "P-8", "items": [{"drug_id": "DRG-Q", "quantity": 1, "unit_price_minor": 500}],
             "complete": True})
    ch = c.get("/v1/charges?admission_id=ADM-8", headers=h).json()["items"]
    assert len(ch) == 2 and {i["status"] for i in ch} == {"void"}


def test_patient_registered_creates_account(ctx):
    c, app, cons = ctx
    publish(app, cons, "patient-events", "PatientRegistered",
            {"patient_id": "P-NEW", "payer_type": "insured", "consent_recorded": True})
    from services.billing.app.models import PatientAccount
    with app.state.session_factory() as s:
        assert s.get(PatientAccount, "P-NEW").payer_type == "insured"


def test_claim_precheck_lists_missing_documents_t7(ctx):
    """Acceptance T7: the fixture patient has no claim documents; pre-check lists every missing one."""
    c, app, cons = ctx
    h = BO()
    inv = c.get("/v1/invoices?patient_id=P-CLAIMGAP", headers=h).json()["items"][0]
    assert inv["type"] == "ipd"
    r = c.post("/v1/claims/precheck", json={"invoice_id": inv["invoice_id"]}, headers=h)
    assert r.status_code == 200
    pc = r.json()
    assert pc["result"] == "issues_found"
    missing = sorted(f["doc_type"] for f in pc["findings"] if f["code"] == "MISSING_DOCUMENT")
    assert missing == ["claim_form", "discharge_summary", "id_proof", "pre_authorization"]
    assert all(f["severity"] == "blocking" and f["rule_id"] == "CLM-DOC-IPD" for f in pc["findings"])
    assert c.post("/v1/claims", json={"invoice_id": inv["invoice_id"], "precheck_id": pc["precheck_id"]},
                  headers=h).status_code == 422
    for d in missing:
        rr = c.post("/v1/claims/documents", json={"invoice_id": inv["invoice_id"], "doc_type": d,
                                                  "filename": f"{d}.pdf"}, headers=h)
        assert rr.status_code == 201 and rr.json()["doc_type"] == d
    pc2 = c.post("/v1/claims/precheck", json={"invoice_id": inv["invoice_id"]}, headers=h).json()
    assert pc2["result"] == "ready" and pc2["findings"] == []
    cl = c.post("/v1/claims", json={"invoice_id": inv["invoice_id"], "precheck_id": pc2["precheck_id"]}, headers=h)
    assert cl.status_code == 201 and cl.json()["status"] == "approved" and cl.json()["insurer_reason_code"] == "OK"
    assert c.get(f"/v1/claims/{cl.json()['claim_id']}", headers=h).json()["invoice_id"] == inv["invoice_id"]
    assert c.get(f"/v1/claims?invoice_id={inv['invoice_id']}", headers=h).json()["total"] == 1
    again = c.post("/v1/claims", json={"invoice_id": inv["invoice_id"], "precheck_id": pc2["precheck_id"]}, headers=h)
    assert again.status_code == 409
    # service token with the precheck scope may run pre-checks
    sv = auth_headers("service", scope="billing:claim:precheck")
    assert c.post("/v1/claims/precheck", json={"invoice_id": inv["invoice_id"]}, headers=sv).status_code == 200


def test_precheck_insurance_rules_and_mock_insurer(ctx, monkeypatch):
    c, app, cons = ctx
    h = BO()
    inv = c.get("/v1/invoices?patient_id=P-CLAIMGAP", headers=h).json()["items"][0]
    monkeypatch.setattr(clients, "get_insurance", lambda pid: None)
    codes = [f["code"] for f in c.post("/v1/claims/precheck", json={"invoice_id": inv["invoice_id"]}, headers=h).json()["findings"]]
    assert "INSURANCE_MISSING" in codes
    monkeypatch.setattr(clients, "get_insurance", lambda pid: {**INS, "valid_to": "2025-01-01"})
    codes = [f["code"] for f in c.post("/v1/claims/precheck", json={"invoice_id": inv["invoice_id"]}, headers=h).json()["findings"]]
    assert "INSURANCE_EXPIRED" in codes
    assert logic.insurer_decision("REJ-1", 100) == ("rejected", "POLICY_INACTIVE")
    assert logic.insurer_decision("POL-1", 20000001) == ("queried", "HIGH_AMOUNT")
    assert logic.insurer_decision("POL-1", 20000000) == ("approved", "OK")
    r = c.post("/v1/mock-insurer/claims", json={"policy_number": "REJ-9", "amount": "10.00", "invoice_id": "INV-1"}, headers=h)
    assert r.json() == {"decision": "rejected", "reason_code": "POLICY_INACTIVE"}
    assert c.post("/v1/claims/documents", json={"invoice_id": "INV-NOPE", "doc_type": "id_proof", "filename": "a"},
                  headers=h).status_code == 404


def test_logic_helpers():
    assert logic.fmt(125000) == "1250.00" and logic.parse_money("1250.5") == 125050
    assert logic.stay_days(*[__import__("datetime").datetime(2026, 1, 1, 8), __import__("datetime").datetime(2026, 1, 1, 9)]) == 1
    with pytest.raises(ValueError):
        logic.parse_money("12.345")


def test_blob_storage_roundtrip(tmp_path, monkeypatch):
    from services.billing.app import pdf

    monkeypatch.setattr(pdf.config, "work_dir", lambda *parts: tmp_path.joinpath(*parts[:-1], parts[-1]) if False else (tmp_path.joinpath(*parts[:-1]).mkdir(parents=True, exist_ok=True) or tmp_path.joinpath(*parts)))
    blobs: dict[str, bytes] = {}

    class _FakeDownloader:
        def __init__(self, data: bytes):
            self._data = data

        def readall(self) -> bytes:
            return self._data

    class _FakeBlobClient:
        def __init__(self, name: str):
            self._name = name

        def download_blob(self):
            if self._name not in blobs:
                raise KeyError(self._name)
            return _FakeDownloader(blobs[self._name])

    class _FakeContainer:
        def create_container(self):
            return None

        def upload_blob(self, *, name: str, data: bytes, overwrite: bool = True, content_settings=None):
            blobs[name] = data

        def get_blob_client(self, name: str):
            return _FakeBlobClient(name)

    cc = _FakeContainer()
    raw = pdf.make_pdf(["INVOICE INV-BLOB-1", "Total 100.00"])
    name = pdf.save_pdf("INV-BLOB-1", raw, container_client=cc)
    assert name == "INV-BLOB-1.pdf" and blobs["INV-BLOB-1.pdf"] == raw
    (tmp_path / "invoices" / "INV-BLOB-1.pdf").unlink()
    assert pdf.load_pdf("INV-BLOB-1", container_client=cc) == raw
    assert pdf.load_pdf("INV-MISSING", container_client=cc) is None
