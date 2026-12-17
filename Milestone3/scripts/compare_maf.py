"""Compare plain OperationsAgent vs MafOperationsAgent on identical tool snapshots (06 9.2).

Usage:
    python scripts/compare_maf.py [--dry-run] [--output evaluation/results/maf_comparison.json]
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agents.base.llm import FakeLLM  # noqa: E402
from agents.base.models import AgentRequest, Caller  # noqa: E402
from agents.operations.agent import FIG_SKILLS, OperationsAgent  # noqa: E402
from common.mcp import StubToolClient, ToolResult  # noqa: E402
from experiments.maf.operations_agent import MafOperationsAgent  # noqa: E402


def _tr(data: dict, kind: str = "service_api", ref: str = "GET /x") -> ToolResult:
    return ToolResult(ok=True, data=data, meta={"source": {"kind": kind, "ref": ref}})


def _stub_tools() -> StubToolClient:
    occ = {"occupancy_ratio": 0.90, "wards": [{"name": "ICU", "occupancy_ratio": 0.90, "occupied": 9, "total": 10}]}
    wt = {
        "overall": {"checked_in": 30, "waiting_now": 12, "avg_wait_min": 5.5, "p90_wait_min": 70.0, "no_show_rate": 0.1},
        "no_show_risk": [{"department_id": "DEP-1", "expected_no_shows": 2.5, "basis_rate": 0.1}],
    }
    return StubToolClient({
        "operations_metrics.get_occupancy": _tr(occ, ref="GET /v1/beds/occupancy"),
        "operations_metrics.get_waiting_times": _tr(wt, ref="GET /v1/appointments/waiting-times"),
        "operations_metrics.get_stock_alerts": _tr(
            {"items": [{"drug_id": "DR-1", "name": "Paracetamol", "on_hand": 1, "reorder_level": 5}], "total": 1},
            ref="GET /v1/stock?below_reorder=true",
        ),
        "operations_metrics.query_metrics": lambda a: _tr(
            {"name": a["name"], "window_minutes": 60, "rows": [{"dims": {"service": "s1", "agent": "a", "status": "ok"}, "value": 1.0}]},
            kind="monitor_query",
            ref=f"query:{a['name']}@60m",
        ),
    })


async def _collect_and_compose(ag: Any, caller: Caller) -> Any:
    figs: list[dict] = []
    missing: list[str] = []
    for skill in FIG_SKILLS:
        r = await ag.run(AgentRequest(agent="operations", skill=skill, input={}, caller=caller))
        figs.extend((r.result or {}).get("figures", []))
        missing.extend((r.result or {}).get("missing", []))
    return await ag.run(
        AgentRequest(
            agent="operations",
            skill="compose_brief",
            input={
                "figures": figs,
                "missing": missing,
                "window_from": "2026-12-16T06:00:00Z",
                "window_to": "2026-12-17T06:00:00Z",
                "trigger": "on_demand",
            },
            caller=caller,
        )
    )


async def run_comparison() -> dict[str, Any]:
    caller = Caller(sub="U-AD1", role="administrator", token="stub-tok")  # noqa: S106
    plain = OperationsAgent(llm=FakeLLM(), tools=_stub_tools())
    maf = MafOperationsAgent(llm=FakeLLM(), tools=_stub_tools())
    r_plain, r_maf = await _collect_and_compose(plain, caller), await _collect_and_compose(maf, caller)
    return {
        "plain_status": r_plain.status,
        "maf_status": r_maf.status,
        "maf_package_installed": maf._has_maf,
        "allowlist": maf.build_maf_tools(),
        "surge_equal": (r_plain.result or {}).get("surge") == (r_maf.result or {}).get("surge"),
        "figures_equal": (r_plain.result or {}).get("figures") == (r_maf.result or {}).get("figures"),
        "brief_equal": (r_plain.result or {}).get("brief_markdown") == (r_maf.result or {}).get("brief_markdown"),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Compare LangGraph OperationsAgent and MAF OperationsAgent.")
    ap.add_argument("--dry-run", action="store_true", help="Run deterministic offline comparison.")
    ap.add_argument("--output", type=Path, default=None, help="Optional JSON output path.")
    args = ap.parse_args(argv)

    report = asyncio.run(run_comparison())
    payload = json.dumps(report, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(payload + "\n", encoding="utf-8")
    print(payload)
    ok = report["plain_status"] == "COMPLETED" and report["maf_status"] == "COMPLETED" and report["brief_equal"]
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
