"""A2A server helper and AgentCard builder (06 section 6).

Endpoints:
  GET  /.well-known/agent-card.json
  GET  /.well-known/agent.json
  POST /a2a                              (JSON-RPC 2.0 message/send)
  GET  /health
  GET  /ready
"""
from __future__ import annotations

import importlib
import uuid
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from agents.base.models import AgentRequest, AgentResult
from common import auth, config
from common import logging as shlog
from common.errors import AppError
from common.telemetry import continue_trace, start_span

AGENT_VERSION = "1.0.0"

AGENT_SPECS: dict[str, dict[str, Any]] = {
    "concierge": {
        "card_name": "concierge-agent",
        "env_url": "A2A_CONCIERGE_URL",
        "port": 8301,
        "autonomy": "L3",
        "allowed_roles": ["patient", "receptionist"],
        "description": (
            "Books, reschedules and cancels appointments by conversation and answers hospital FAQs. "
            "AI-generated; no medical advice."
        ),
        "skills": {
            "book": {
                "name": "Book an appointment",
                "description": "Proposes free slots and books one after explicit confirmation.",
                "tags": ["appointments", "L3"],
                "examples": ["I need a skin doctor tomorrow morning"],
            },
            "reschedule": {
                "name": "Reschedule an appointment",
                "description": "Moves a booked appointment after explicit confirmation.",
                "tags": ["appointments", "L3"],
                "examples": ["Move my appointment to Friday afternoon"],
            },
            "cancel": {
                "name": "Cancel an appointment",
                "description": "Cancels a booked appointment after explicit confirmation.",
                "tags": ["appointments", "L3"],
                "examples": ["Cancel my appointment"],
            },
            "faq": {
                "name": "Hospital FAQ",
                "description": "Answers from the hospital knowledge base with citations.",
                "tags": ["rag", "L1"],
                "examples": ["What are the visiting hours?"],
            },
        },
    },
    "triage": {
        "card_name": "triage-agent",
        "env_url": "A2A_TRIAGE_URL",
        "port": 8302,
        "autonomy": "L1",
        "allowed_roles": ["nurse", "doctor"],
        "description": (
            "Collects symptoms, runs emergency red-flag rules first, suggests urgency and department. "
            "Decision support only."
        ),
        "skills": {
            "triage": {
                "name": "Symptom triage",
                "description": "Runs red-flag rules first, then suggests urgency and department.",
                "tags": ["triage", "L1"],
                "examples": ["Mild sore throat for two days"],
            }
        },
    },
    "clinical_docs": {
        "card_name": "clinical-docs-agent",
        "env_url": "A2A_CLINICAL_DOCS_URL",
        "port": 8303,
        "autonomy": "L2",
        "allowed_roles": ["doctor"],
        "description": (
            "Drafts encounter and discharge summaries from recorded data with a source for every statement. "
            "Drafts only."
        ),
        "skills": {
            "encounter_summary": {
                "name": "Draft encounter summary",
                "description": "Drafts a sourced encounter summary for doctor approval.",
                "tags": ["clinical_docs", "L2"],
                "examples": ["Draft the encounter summary"],
            },
            "discharge_summary": {
                "name": "Draft discharge summary",
                "description": "Drafts a sourced inpatient discharge summary for doctor approval.",
                "tags": ["clinical_docs", "L2"],
                "examples": ["Draft the discharge summary"],
            },
        },
    },
    "lab_results": {
        "card_name": "lab-results-agent",
        "env_url": "A2A_LAB_RESULTS_URL",
        "port": 8304,
        "autonomy": "L2",
        "allowed_roles": ["doctor"],
        "description": (
            "Flags abnormal lab results, alerts the ordering doctor to critical values, "
            "drafts patient explanations for doctor approval."
        ),
        "skills": {
            "review_result": {
                "name": "Review lab results",
                "description": "Flags abnormal values and drafts a patient explanation for approval.",
                "tags": ["lab_results", "L2"],
                "examples": ["Explain the lab results"],
            },
            "critical_alert": {
                "name": "Critical lab alert",
                "description": "Notifies the ordering doctor of critical lab values.",
                "tags": ["lab_results", "L3"],
                "examples": ["Critical potassium alert"],
            },
        },
    },
    "pharmacy_safety": {
        "card_name": "pharmacy-safety-agent",
        "env_url": "A2A_PHARMACY_SAFETY_URL",
        "port": 8305,
        "autonomy": "L1",
        "allowed_roles": ["pharmacist", "doctor"],
        "description": (
            "Checks interactions, allergies, dose ranges and stock for a prescription with "
            "knowledge-base sources. Warnings only."
        ),
        "skills": {
            "check_prescription": {
                "name": "Check prescription safety",
                "description": "Returns interaction, allergy, dose and stock warnings with KB citations.",
                "tags": ["pharmacy", "L1"],
                "examples": ["Check prescription safety"],
            }
        },
    },
    "billing_insurance": {
        "card_name": "billing-insurance-agent",
        "env_url": "A2A_BILLING_INSURANCE_URL",
        "port": 8306,
        "autonomy": "L2",
        "allowed_roles": ["billing_officer"],
        "description": (
            "Pre-checks insurance claims, explains bills in plain language from invoice data, "
            "flags anomalies."
        ),
        "skills": {
            "precheck_claim": {
                "name": "Pre-check insurance claim",
                "description": "Runs claim pre-check and requests approval when ready.",
                "tags": ["billing", "L2"],
                "examples": ["Pre-check claim for invoice"],
            },
            "explain_bill": {
                "name": "Explain hospital bill",
                "description": "Explains invoice lines strictly from billed amounts.",
                "tags": ["billing", "L1"],
                "examples": ["Explain the bill"],
            },
        },
    },
    "operations": {
        "card_name": "operations-agent",
        "env_url": "A2A_OPERATIONS_URL",
        "port": 8307,
        "autonomy": "L1",
        "allowed_roles": ["administrator"],
        "description": (
            "Produces the daily operations brief and surge warnings; every figure links to its source."
        ),
        "skills": {
            sk: {
                "name": sk.replace("_", " ").capitalize(),
                "description": f"Operations skill {sk}.",
                "tags": ["operations", "L1"],
                "examples": [f"Run {sk}"],
            }
            for sk in (
                "occupancy",
                "waiting_times",
                "no_show_risk",
                "stock_alerts",
                "platform_health",
                "compose_brief",
                "surge_check",
            )
        },
    },
}


def _agent_skill_ids(agent_key: str) -> list[str]:
    cls_name = "".join(p.capitalize() for p in agent_key.split("_")) + "Agent"
    try:
        mod = importlib.import_module(f"agents.{agent_key}.agent")
        cls = getattr(mod, cls_name)
        inst = cls.__new__(cls)
        from agents.base.base import BaseAgent
        BaseAgent.__init__(inst)
        cls.__init__(inst)
        if getattr(inst, "skills", None):
            return list(inst.skills.keys())
    except Exception:  # noqa: BLE001
        pass
    return list(AGENT_SPECS[agent_key]["skills"].keys())


def build_card(agent_key: str, base_url: str | None = None) -> dict[str, Any]:
    """Build the A2A AgentCard JSON (06 6.2), syncing skill ids from the agent's SkillSpecs."""
    meta = AGENT_SPECS[agent_key]
    url = (base_url or config.get(meta["env_url"]) or f"http://localhost:{meta['port']}").rstrip("/")
    skill_ids = _agent_skill_ids(agent_key)
    skills = []
    for sid in skill_ids:
        smeta = meta["skills"].get(sid, {})
        skills.append({
            "id": sid,
            "name": smeta.get("name", sid),
            "description": smeta.get("description", sid),
            "tags": smeta.get("tags", [agent_key, meta["autonomy"]]),
            "inputModes": ["application/json"],
            "outputModes": ["application/json"],
            "examples": smeta.get("examples", []),
        })
    return {
        "name": meta["card_name"],
        "description": meta["description"],
        "url": f"{url}/a2a",
        "version": AGENT_VERSION,
        "protocolVersion": "0.3.0",
        "capabilities": {"streaming": False, "pushNotifications": False, "stateTransitionHistory": False},
        "defaultInputModes": ["application/json"],
        "defaultOutputModes": ["application/json"],
        "securitySchemes": {"bearer": {"type": "http", "scheme": "bearer", "bearerFormat": "JWT"}},
        "security": [{"bearer": []}],
        "skills": skills,
    }


def _rpc_err(rpc_id: Any, code: int, message: str, data: Any = None, status: int = 200) -> JSONResponse:
    err: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return JSONResponse({"jsonrpc": "2.0", "id": rpc_id, "error": err}, status_code=status)


def _extract_agent_request(params: dict[str, Any]) -> dict[str, Any] | None:
    msg = params.get("message") or {}
    for p in msg.get("parts") or []:
        if isinstance(p, dict) and p.get("kind") == "data" and isinstance(p.get("data"), dict):
            return p["data"]
        if isinstance(p, dict) and isinstance(p.get("data"), dict):
            return p["data"]
    return None


def _task_state(res: AgentResult) -> str:
    if res.status == "FAILED":
        return "failed"
    if res.status == "COMPLETED":
        st = res.state if isinstance(res.state, dict) else {}
        r = res.result if isinstance(res.result, dict) else {}
        if st.get("pending_confirmation") or r.get("phase") in ("ask_info", "propose", "collect"):
            return "input-required"
    return "completed"


def make_a2a_app(agent_inst: Any, *, verify_jwt: bool = True) -> FastAPI:
    """Create the FastAPI A2A server app for one agent (06 6.1)."""
    agent_key = agent_inst.agent
    meta = AGENT_SPECS[agent_key]
    app = FastAPI(title=meta["card_name"], version=AGENT_VERSION)

    @app.get("/health")
    def health():
        return {"status": "ok", "service": meta["card_name"]}

    @app.get("/metrics")
    def prom_metrics():
        from fastapi.responses import Response

        from common import metrics
        return Response(
            content=metrics.render_prometheus(meta["card_name"]),
            media_type="text/plain; version=0.0.4; charset=utf-8",
        )

    @app.get("/ready")
    def ready():
        jwks_ok = True
        if verify_jwt:
            try:
                auth.get_public_key()
            except Exception:  # noqa: BLE001
                jwks_ok = False
        return JSONResponse(
            {"status": "ready" if jwks_ok else "not_ready", "checks": {"jwks": "ok" if jwks_ok else "fail"}},
            status_code=200 if jwks_ok else 503,
        )

    @app.get("/.well-known/agent-card.json")
    @app.get("/.well-known/agent.json")
    def card():
        return build_card(agent_key)

    @app.post("/a2a")
    async def a2a_rpc(request: Request):
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001
            return _rpc_err(None, -32700, "parse error", status=400)
        rpc_id = body.get("id")
        if body.get("method") != "message/send":
            return _rpc_err(rpc_id, -32601, "method not found")

        target = request.headers.get("x-agent-name")
        if target and target != agent_key:
            return _rpc_err(rpc_id, -32003, "AUTH_FORBIDDEN", {"reason": "agent_mismatch"}, status=403)

        params = body.get("params") or {}
        raw_req = _extract_agent_request(params)
        if not raw_req:
            return _rpc_err(rpc_id, -32602, "missing AgentRequest data part")

        try:
            req = AgentRequest.model_validate(raw_req)
        except Exception as exc:  # noqa: BLE001
            return _rpc_err(rpc_id, -32602, f"invalid AgentRequest: {exc}")

        if verify_jwt:
            hdr = request.headers.get("authorization", "")
            if not hdr.lower().startswith("bearer "):
                return _rpc_err(rpc_id, -32001, "AUTH_INVALID", status=401)
            tok = hdr[7:].strip()
            try:
                user = auth.decode_token(tok)
            except AppError as e:
                return _rpc_err(rpc_id, -32001, e.code, status=401)
            if user.sub != req.caller.sub or user.role != req.caller.role:
                return _rpc_err(rpc_id, -32003, "AUTH_FORBIDDEN", {"reason": "caller_mismatch"}, status=403)
            if not req.caller.token:
                req = req.model_copy(update={"caller": req.caller.model_copy(update={"token": tok})})

        cid = request.headers.get("x-correlation-id") or req.correlation_id
        tp = request.headers.get("traceparent") or req.traceparent
        req = req.model_copy(update={"correlation_id": cid, "traceparent": tp})

        with shlog.bind(correlation_id=cid), continue_trace(tp), start_span(
            "agent.run", {"agent": agent_key, "mode": "a2a", "run_id": req.run_id}
        ):
            res = await agent_inst.run(req)

        state = _task_state(res)
        task_id = f"T-{uuid.uuid4().hex[:12]}"
        ctx_id = req.conversation_id or req.run_id
        task: dict[str, Any] = {
            "id": task_id,
            "contextId": ctx_id,
            "status": {"state": state},
            "artifacts": [
                {
                    "name": "agent_result",
                    "parts": [{"kind": "data", "data": res.model_dump(mode="json")}],
                }
            ],
        }
        if state == "failed":
            task["status"]["message"] = {
                "role": "agent",
                "parts": [{"kind": "text", "text": str(res.error or {"code": "INTERNAL_ERROR"})}],
            }
        return JSONResponse({"jsonrpc": "2.0", "id": rpc_id, "result": task})

    return app
