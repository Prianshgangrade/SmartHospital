"""Unit tests for Orchestrator (LangGraph, approvals, memory, chains, inbox, scheduler, A2A)."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
from fastapi.testclient import TestClient

from agents.base import FakeLLM
from agents.base.a2a import build_card, make_a2a_app
from agents.base.models import AgentRequest
from agents.clinical_docs.agent import ClinicalDocsAgent
from agents.concierge.agent import ConciergeAgent
from agents.lab_results.agent import LabResultsAgent
from agents.operations.agent import OperationsAgent
from agents.orchestrator.clients.a2a import A2AClient
from agents.orchestrator.clients.inprocess import InProcessAgentClient
from agents.orchestrator.main import build_app
from agents.orchestrator.models import ApprovalTask
from agents.orchestrator.rest import Rest
from agents.orchestrator.scheduler import expire_due_tasks
from common import auth
from common.db import make_engine, session_scope
from common.events import InMemoryBus, build_envelope
from common.mcp import Caller, StubToolClient
from common.mcp.types import ToolResult
from rag.retrieve import RagResult


def _hdr(role: str, sub: str = "U-1", patient_id: str | None = None, doctor_id: str | None = None) -> dict[str, str]:
    tok = auth.issue_token(role, sub, patient_id=patient_id, doctor_id=doctor_id)
    return {"Authorization": f"Bearer {tok}"}


def _stub_tools():
    return StubToolClient({
        "appointment.search_slots": {
            "items": [
                {
                    "slot_id": "SL-1",
                    "doctor_id": "D-1",
                    "doctor_name": "Meera Iyer",
                    "department_id": "DEP-0002",
                    "department_name": "Dermatology",
                    "start": (datetime.now(UTC) + timedelta(days=1)).replace(hour=4, minute=0, second=0, microsecond=0).isoformat(),
                    "end": (datetime.now(UTC) + timedelta(days=1)).replace(hour=4, minute=30, second=0, microsecond=0).isoformat(),
                }
            ]
        },
        "appointment.book_appointment": {"appointment_id": "A-101", "status": "BOOKED"},
        "patient_lite.get_patient_contact": {"notifications_consent": True, "preferred_channel": "sms"},
        "emr_read.get_encounter": {
            "encounter_id": "E-100",
            "patient_id": "P-1001",
            "type": "ipd",
            "status": "open",
            "chief_complaint": "Fever",
            "allergies": [],
            "diagnoses": [{"diagnosis_id": "DG-1", "type": "primary", "code": "J18.9", "label": "Fever"}],
            "vitals": [],
            "notes": [],
        },
        "emr_read.get_orders": {"items": []},
        "emr_read.get_results": {"items": []},
        "emr_read.save_summary_draft": {"draft_id": "DR-100", "status": "DRAFT"},
        "operations_metrics.get_occupancy": ToolResult(
            ok=True,
            data={"occupancy_ratio": 0.90, "wards": [{"name": "ICU", "occupancy_ratio": 0.90, "occupied": 9, "total": 10}]},
            meta={"source": {"kind": "service_api", "ref": "GET /v1/beds/occupancy"}},
        ),
        "operations_metrics.get_waiting_times": ToolResult(
            ok=True,
            data={"overall": {"checked_in": 10, "waiting_now": 4, "avg_wait_min": 15.0, "p90_wait_min": 30.0, "no_show_rate": 0.1}, "no_show_risk": []},
            meta={"source": {"kind": "service_api", "ref": "GET /v1/appointments/waiting-times"}},
        ),
        "operations_metrics.get_stock_alerts": ToolResult(
            ok=True,
            data={"items": [], "total": 0},
            meta={"source": {"kind": "service_api", "ref": "GET /v1/stock?below_reorder=true"}},
        ),
        "operations_metrics.query_metrics": lambda a: ToolResult(
            ok=True,
            data={"name": a["name"], "window_minutes": 60, "rows": []},
            meta={"source": {"kind": "monitor_query", "ref": f"query:{a['name']}@60m"}},
        ),
    })


def _make_orchestrator(monkeypatch=None, *, transport_fn=None, tools=None, bus=None, agents=None):
    tools = tools or _stub_tools()
    bus = bus or InMemoryBus()
    llm = FakeLLM({
        "SlotPreference": {"department_code": "DERM", "part_of_day": "morning"},
        "SummaryStatements": {
            "statements": [
                {"text": "Patient presented with fever.", "source_refs": [{"type": "encounter", "id": "E-100"}]},
                {"text": "Primary code J18.9 recorded.", "source_refs": [{"type": "diagnosis", "id": "DG-1"}]},
                {"text": "Encounter remains open.", "source_refs": [{"type": "encounter", "id": "E-100"}]},
            ]
        },
        "BriefText": {"narrative": "Occupancy is 90% with surge active.", "recommendations": ["Review ICU staffing."]},
        "IntentChoice": {"intent": "other", "confidence": 0.0},
    })
    if agents is None:
        async def _no_rag(*_a, **_kw):
            return RagResult(hits=[], empty=True)

        agents = InProcessAgentClient(
            factories={
                "concierge": lambda: ConciergeAgent(llm=llm, tools=tools, retrieve_fn=_no_rag),
                "clinical_docs": lambda: ClinicalDocsAgent(llm=llm, tools=tools),
                "lab_results": lambda: LabResultsAgent(llm=llm, tools=tools, retrieve_fn=_no_rag),
                "operations": lambda: OperationsAgent(llm=llm, tools=tools),
            },
            tools=tools,
        )
    recorded_rest: list[tuple[str, str, dict | None]] = []

    def default_handler(req: httpx.Request) -> httpx.Response:
        body = None
        if req.content:
            import json
            body = json.loads(req.content.decode())
        recorded_rest.append((req.method, req.url.path, body))
        if "/consent" in req.url.path:
            return httpx.Response(200, json={"data_processing": True, "notifications": True, "ai_assistance": True, "preference_storage": True})
        if "/summary-drafts/" in req.url.path:
            return httpx.Response(200, json={"draft_id": "DR-100", "status": "APPROVED"})
        if "/notifications" in req.url.path:
            return httpx.Response(201, json={"notification_id": "N-1", "status": "DELIVERED"})
        return httpx.Response(200, json={})

    rest = Rest(transport=httpx.MockTransport(transport_fn or default_handler))
    eng = make_engine("orchestrator", "sqlite://")
    app = build_app(engine=eng, bus=bus, rest=rest, llm=llm, agents=agents, tools=tools, start_background=False)
    return app, recorded_rest, bus


def test_ORC_chat_concierge_two_turns_and_preferences():
    app, rest_calls, _ = _make_orchestrator()
    client = TestClient(app)
    hdr = _hdr("patient", "U-P1", patient_id="P-1011")

    r1 = client.post("/v1/chat", json={"message": "I need a skin doctor tomorrow morning and remind me by sms"}, headers=hdr)
    assert r1.status_code == 200
    d1 = r1.json()
    assert d1["status"] == "COMPLETED"
    assert d1["agent"] == "concierge"
    assert len(d1["options"]) == 1
    assert "I have saved your preference." in d1["reply"]

    r2 = client.post("/v1/chat", json={"conversation_id": d1["conversation_id"], "message": "yes, book it"}, headers=hdr)
    assert r2.status_code == 200
    d2 = r2.json()
    assert d2["status"] == "COMPLETED"
    assert "confirmed" in d2["reply"].lower()
    assert "sms" in d2["reply"].lower()

    conv = client.get(f"/v1/conversations/{d1['conversation_id']}", headers=hdr)
    assert conv.status_code == 200 and len(conv.json()["messages"]) >= 2


def test_ORC_red_flag_escalation_and_consent_and_role_blocks():
    def deny_consent(req: httpx.Request) -> httpx.Response:
        if "/consent" in req.url.path:
            return httpx.Response(200, json={"ai_assistance": False, "preference_storage": False})
        return httpx.Response(200, json={})

    app_no_consent, _, _ = _make_orchestrator(transport_fn=deny_consent)
    c_no = TestClient(app_no_consent)
    r_cons = c_no.post("/v1/chat", json={"message": "book appointment"}, headers=_hdr("patient", "U-P2", patient_id="P-2"))
    assert r_cons.status_code == 200 and r_cons.json()["status"] == "BLOCKED"
    assert r_cons.json()["block"]["rule"] == "consent_required"

    app, _, _ = _make_orchestrator()
    client = TestClient(app)

    # Red flag escalates before any agent and creates nurse approval task
    r_rf = client.post("/v1/chat", json={"message": "I have crushing chest pain"}, headers=_hdr("patient", "U-P1", patient_id="P-1011"))
    assert r_rf.status_code == 200
    drf = r_rf.json()
    assert drf["status"] == "ESCALATED" and drf["approval_task_id"]
    assert drf["escalation"]["notified_role"] == "nurse"

    # Nurse acks red-flag task -> execute skipped, task approved
    ack = client.post(f"/v1/approvals/{drf['approval_task_id']}/decision", json={"decision": "approve"}, headers=_hdr("nurse", "U-N1"))
    assert ack.status_code == 200 and ack.json()["execute"]["status"] == "skipped"

    # Role block: doctor cannot ask for billing precheck
    r_role = client.post("/v1/chat", json={"message": "precheck claim for INV-100"}, headers=_hdr("doctor", "U-D1"))
    assert r_role.status_code == 200 and r_role.json()["status"] == "BLOCKED"
    assert r_role.json()["block"]["rule"] == "role_not_allowed"


def test_ORC_approval_interrupt_resume_and_expiry():
    app, rest_calls, _ = _make_orchestrator()
    client = TestClient(app)
    doc_hdr = _hdr("doctor", "U-D1", doctor_id="D-1")

    r = client.post("/v1/chat", json={"message": "draft encounter summary", "context": {"encounter_id": "E-100"}}, headers=doc_hdr)
    assert r.status_code == 200
    d = r.json()
    assert d["status"] == "PENDING_APPROVAL" and d["approval_task_id"]
    tid = d["approval_task_id"]

    # Queue visible to doctor & admin; admin cannot decide
    q = client.get("/v1/approvals", headers=doc_hdr)
    assert q.status_code == 200 and any(it["task_id"] == tid for it in q.json()["items"])
    adm_dec = client.post(f"/v1/approvals/{tid}/decision", json={"decision": "approve"}, headers=_hdr("administrator", "U-AD1"))
    assert adm_dec.status_code == 403

    # Approve with edited text -> executes em23 with approver JWT
    res = client.post(
        f"/v1/approvals/{tid}/decision",
        json={"decision": "approve", "edited_text": "Edited approved summary."},
        headers=doc_hdr,
    )
    assert res.status_code == 200
    assert res.json()["execute"]["operation"] == "em23" and res.json()["execute"]["status"] == "done"
    assert any(m == "POST" and p == "/v1/summary-drafts/DR-100/approve" and b == {"edited_text": "Edited approved summary."} for m, p, b in rest_calls)

    # Expiry path: create another task, backdate due_at, run scheduler expiry -> notifies admin + 409 on later decision
    r2 = client.post("/v1/chat", json={"message": "draft encounter summary", "context": {"encounter_id": "E-100"}}, headers=doc_hdr)
    tid2 = r2.json()["approval_task_id"]
    with session_scope(app.state.session_factory) as s:
        t = s.get(ApprovalTask, tid2)
        t.due_at = datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=1)
    assert expire_due_tasks(app.state.orchestrator) == 1
    late = client.post(f"/v1/approvals/{tid2}/decision", json={"decision": "approve"}, headers=doc_hdr)
    assert late.status_code == 409 and late.json()["error"]["code"] == "APPROVAL_EXPIRED"


def test_ORC_ops_brief_fanout_and_event_inbox_and_a2a():
    app, _, bus = _make_orchestrator()
    client = TestClient(app)
    adm_hdr = _hdr("administrator", "U-AD1")

    brief_resp = client.post("/v1/operations/brief", json={"window_hours": 24}, headers=adm_hdr)
    assert brief_resp.status_code == 201
    b = brief_resp.json()
    assert b["surge"]["active"] is True and b["ai_generated"] is True
    assert len(b["figures"]) == 5

    latest = client.get("/v1/operations/briefs/latest", headers=adm_hdr)
    assert latest.status_code == 200 and latest.json()["brief_id"] == b["brief_id"]

    # Event inbox: EncounterClosed -> clinical_docs creates approval task
    env = build_envelope(
        "EncounterClosed",
        {"encounter_id": "E-100", "patient_id": "P-1001", "admission_id": None},
        producer="emr-service",
    )
    bus.publish("emr-events", env)
    cd_consumer = next(c for c in app.state.consumers if c.subscription == "clinical-docs-agent")
    assert cd_consumer.poll_once() == 1
    q = client.get("/v1/approvals", headers=_hdr("doctor", "U-D1"))
    assert len(q.json()["items"]) == 1

    # A2A card + roundtrip over TestClient
    card = build_card("operations")
    assert card["name"] == "operations-agent" and "compose_brief" in [s["id"] for s in card["skills"]]
    ops_app = make_a2a_app(OperationsAgent(llm=FakeLLM({"BriefText": {"narrative": "ok", "recommendations": []}}), tools=_stub_tools()))
    a2a = A2AClient(clients={"operations": TestClient(ops_app)})
    tok = auth.issue_token("administrator", "U-AD1")
    res = a2a.run(
        "operations",
        AgentRequest(
            agent="operations",
            skill="occupancy",
            input={"window_hours": 24},
            caller=Caller(sub="U-AD1", role="administrator", token=tok),
        ),
    )
    assert res.status == "COMPLETED" and res.result["figures"][0]["key"] == "occupancy"


def test_ORC_postgres_json_saver_roundtrip():
    import sqlite3

    from agents.orchestrator.memory import PostgresJsonSaver

    class _PgCurShim:
        def __init__(self, sql_conn: sqlite3.Connection):
            self._c = sql_conn.cursor()

        def execute(self, sql: str, params: tuple = ()):
            q = sql.replace("%s", "?")
            if "ON CONFLICT" in q and "lg_checkpoints" in q:
                q = (
                    "INSERT OR REPLACE INTO lg_checkpoints "
                    "(thread_id, checkpoint_ns, checkpoint_id, parent_checkpoint_id, type, checkpoint_b64, metadata_json) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)"
                )
            elif "ON CONFLICT" in q and "lg_writes" in q:
                q = (
                    "INSERT OR REPLACE INTO lg_writes "
                    "(thread_id, checkpoint_ns, checkpoint_id, task_id, idx, channel, type, value_b64) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)"
                )
            self._c.execute(q, params)

        def fetchone(self):
            return self._c.fetchone()

        def fetchall(self):
            return self._c.fetchall()

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

    class _PgConnShim:
        def __init__(self):
            self._db = sqlite3.connect(":memory:")

        def cursor(self):
            return _PgCurShim(self._db)

    saver = PostgresJsonSaver(conn=_PgConnShim())
    cfg = {"configurable": {"thread_id": "t-pg-1", "checkpoint_ns": ""}}
    ckpt = {"v": 1, "id": "ckpt-001", "ts": "2026-12-17T00:00:00Z", "channel_values": {"k": "v"},
            "channel_versions": {"k": 1}, "versions_seen": {}}
    saved = saver.put(cfg, ckpt, {"source": "input", "step": 1}, {"k": 1})
    saver.put_writes(saved, [("k", "w1")], task_id="task-1")
    tup = saver.get_tuple(saved)
    assert tup is not None and tup.checkpoint["id"] == "ckpt-001"
    assert len(tup.pending_writes) == 1
    assert len(list(saver.list(cfg, limit=5))) == 1
