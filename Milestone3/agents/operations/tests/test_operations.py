import asyncio
from datetime import UTC, datetime

from agents.base import FakeLLM
from agents.base.models import AgentRequest
from agents.operations.agent import FIG_SKILLS, OperationsAgent
from common import metrics
from common.mcp import Caller, StubToolClient
from common.mcp.types import ToolError, ToolResult

CALLER = Caller(sub="u-admin", role="administrator", token="t")
NOW = datetime(2026, 12, 17, 6, 0, tzinfo=UTC)


def tr(data, kind="service_api", ref="GET /x"):
    return ToolResult(ok=True, data=data, meta={"source": {"kind": kind, "ref": ref}})


def stubs(icu=0.5, p90_min=10.0, fail=()):
    occ = {"occupancy_ratio": 0.6, "wards": [{"name": "ICU", "occupancy_ratio": icu, "occupied": 4, "total": 8}]}
    wt = {"overall": {"checked_in": 30, "waiting_now": 12, "avg_wait_min": 5.5, "p90_wait_min": p90_min, "no_show_rate": 0.1},
          "no_show_risk": [{"department_id": "DEP-1", "expected_no_shows": 2.5, "basis_rate": 0.1}]}
    d = {
        "operations_metrics.get_occupancy": tr(occ, ref="GET /v1/beds/occupancy"),
        "operations_metrics.get_waiting_times": tr(wt, ref="GET /v1/appointments/waiting-times"),
        "operations_metrics.get_stock_alerts": tr({"items": [{"drug_id": "DR-1", "name": "x", "on_hand": 1, "reorder_level": 5}], "total": 3},
                                                  ref="GET /v1/stock?below_reorder=true"),
        "operations_metrics.query_metrics": lambda a: tr({"name": a["name"], "window_minutes": 60, "rows": [
            {"dims": {"service": "s1", "agent": "a", "status": "ok"}, "value": 1.0}]}, "monitor_query", f"query:{a['name']}@60m"),
    }
    for f in fail:
        d[f] = ToolResult(ok=False, error=ToolError(code="DEP_UNAVAILABLE", message="down", status=503))
    return d


def agent(llm=None, **kw):
    return OperationsAgent(llm=llm or FakeLLM(), tools=StubToolClient(stubs(**kw)), clock=lambda: NOW)


def run(a, skill, inp):
    return asyncio.run(a.run(AgentRequest(agent="operations", skill=skill, input=inp, caller=CALLER)))


def build(a):
    figs, missing, warns = [], [], []
    for s in FIG_SKILLS:
        r = run(a, s, {})
        assert r.status == "COMPLETED", r
        figs += r.result["figures"]
        missing += r.result["missing"]
        warns += r.warnings
    return figs, missing, warns


def compose(a, figs, missing):
    return run(a, "compose_brief", {"figures": figs, "missing": missing, "window_from": "2026-12-16T06:00:00Z",
                                    "window_to": "2026-12-17T06:00:00Z", "trigger": "on_demand"})


def test_brief_has_five_figures_each_with_source():
    figs, missing, _ = build(agent())
    assert sorted(f["key"] for f in figs) == sorted(FIG_SKILLS) and missing == []
    assert all(f["source"]["kind"] in ("service_api", "monitor_query") and f["source"]["ref"] for f in figs)
    r = compose(agent(), figs, missing)
    assert r.status == "COMPLETED" and len(r.result["figures"]) == 5
    assert r.result["narrative_source"] == "template"   # FakeLLM() has no script -> template (numbers from figures)
    assert "Occupancy 60%" in r.result["narrative"] and "3 drugs below reorder level" in r.result["narrative"]
    assert "patient_id" not in str(r.result)


def test_surge_by_code_not_by_model():
    llm = FakeLLM({"BriefText": {"narrative": "No surge today.", "recommendations": []}})
    a = agent(llm, icu=0.875)
    figs, missing, _ = build(a)
    r = compose(a, figs, missing)
    assert r.result["surge"]["active"] is True and r.result["surge"]["reasons"] == ["occupancy"]
    r = run(agent(icu=0.5, p90_min=90), "surge_check", {})
    assert r.result["surge"]["active"] is True and r.result["surge"]["reasons"] == ["wait"]
    r = run(agent(icu=0.5, p90_min=10), "surge_check", {})
    assert r.result["surge"]["active"] is False and r.result["recommendations"] == []


def test_numbers_must_appear_in_figures_else_template_and_block_counted():
    bad = FakeLLM({"BriefText": {"narrative": "Occupancy is 99% today.", "recommendations": []}})
    figs, missing, _ = build(agent())
    before = metrics.get_total("sh.agent.guardrail_blocks", agent="operations", rule="ungrounded")
    r = compose(agent(bad), figs, missing)
    assert r.status == "COMPLETED" and r.result["narrative_source"] == "template"
    assert metrics.get_total("sh.agent.guardrail_blocks", agent="operations", rule="ungrounded") == before + 1
    ok = FakeLLM({"BriefText": {"narrative": "Occupancy is 60% with 12 waiting.", "recommendations": []}})
    r = compose(agent(ok), figs, missing)
    assert r.result["narrative_source"] == "model" and r.result["narrative"].startswith("Occupancy is 60%")


def test_failing_tool_goes_to_missing_others_intact():
    a = agent(fail=("operations_metrics.get_stock_alerts",))
    figs, missing, warns = build(a)
    assert missing == ["stock_alerts"] and len(figs) == 4
    assert "tool_error:get_stock_alerts:DEP_UNAVAILABLE" in warns
    r = compose(a, figs, missing)
    assert r.status == "COMPLETED" and "stock_alerts" in r.result["narrative"]


def test_figure_without_source_is_dropped():
    figs, missing, _ = build(agent())
    figs[0]["source"] = None
    r = compose(agent(), figs, missing)
    assert len(r.result["figures"]) == 4
