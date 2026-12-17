"""Operations Agent (AG-007): figure builders (deterministic, one MCP call each), compose_brief, surge_check.
Every figure carries source = the tool meta.source. The LLM only phrases narrative/recommendations (A1, D48)."""
from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import guardrails as gr
from agents.base import AgentContext, BaseAgent, SkillOutput, SkillSpec
from agents.base.models import Source
from agents.operations import config as cfg
from agents.operations import rules
from agents.operations.models import (
    BriefText,
    ComposeInput,
    ComposeOutput,
    Figure,
    FigureInput,
    FigureOutput,
    FigureSource,
    Surge,
    SurgeOutput,
)
from agents.operations.prompts import load_step
from common.errors import AppError

FIG_SKILLS = ("occupancy", "waiting_times", "no_show_risk", "stock_alerts", "platform_health")
S = cfg.SERVER


def _utc(d: datetime) -> str:
    return d.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ") if d.tzinfo else d.strftime("%Y-%m-%dT%H:%M:%SZ")


def _fnum(v: Any, default: float = 0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _src(res) -> FigureSource | None:
    s = (res.meta or {}).get("source") if res is not None else None
    if s and s.get("kind") and s.get("ref"):
        return FigureSource(kind=s["kind"], ref=s["ref"])
    return None


class OperationsAgent(BaseAgent):
    agent = "operations"

    def __init__(self, llm=None, tools=None, retrieve_fn=None, *, prompt_version: str = cfg.ACTIVE_PROMPT_VERSION,
                 clock: Callable[[], datetime] | None = None):
        super().__init__(llm, tools, retrieve_fn)
        self.prompt_version = prompt_version
        self.clock = clock or (lambda: datetime.now(UTC))
        for sk in FIG_SKILLS:
            self.register(SkillSpec(sk, FigureInput, self._builder(sk), max_tokens=0))
        self.register(SkillSpec("compose_brief", ComposeInput, self._compose, max_tokens=900))
        self.register(SkillSpec("surge_check", FigureInput, self._surge_check, max_tokens=600))

    # ------------------------------------------------------------------ figure builders
    def _builder(self, key: str):
        async def handler(ctx: AgentContext, inp: FigureInput) -> SkillOutput:
            fig, warns = await getattr(self, f"_fig_{key}")(ctx, inp)
            out = FigureOutput(figures=[fig] if fig else [], missing=[] if fig else [key])
            return SkillOutput(result=out.model_dump(mode="json"), warnings=warns,
                               sources=[Source(kind="query", id=fig.source.ref)] if fig and fig.source else [])
        return handler

    async def _call(self, ctx: AgentContext, tool: str, args: dict):
        """(ToolResult | None, warning | None)."""
        try:
            r = await ctx.tool(S, tool, args)
        except AppError as e:  # DepUnavailable, GuardrailBlocked...
            return None, f"tool_error:{tool}:{e.code}"
        if not r.ok:
            return None, f"tool_error:{tool}:{r.error.code if r.error else 'INTERNAL_ERROR'}"
        return r, None

    def _window(self, inp: FigureInput) -> tuple[datetime, datetime]:
        to = self.clock()
        return to - timedelta(hours=inp.window_hours), to

    async def _fig_occupancy(self, ctx, inp):
        r, w = await self._call(ctx, "get_occupancy", {})
        if r is None:
            return None, [w]
        d = r.data or {}
        overall = _fnum(d.get("occupancy_ratio", d.get("ratio")))
        wards = [{"ward": str(x.get("name") or x.get("ward") or x.get("ward_id")),
                  "ratio": _fnum(x.get("occupancy_ratio", x.get("ratio"))),
                  "occupied": int(x.get("occupied") or 0), "total": int(x.get("total") or 0)}
                 for x in d.get("wards", [])]
        mx = max([overall] + [x["ratio"] for x in wards])
        return Figure(key="occupancy", label="Bed occupancy", unit="ratio", source=_src(r),
                      value={"overall_ratio": overall, "max_ratio": mx, "wards": wards}), []

    async def _wt(self, ctx, inp):
        f, t = self._window(inp)
        return await self._call(ctx, "get_waiting_times", {"from_": _utc(f), "to": _utc(t)})

    async def _fig_waiting_times(self, ctx, inp):
        r, w = await self._wt(ctx, inp)
        if r is None:
            return None, [w]
        o = (r.data or {}).get("overall", {})
        p90 = _fnum(o.get("p90_wait_min"))
        return Figure(key="waiting_times", label="OPD waiting times", unit="min", source=_src(r), value={
            "checked_in": int(o.get("checked_in") or 0), "waiting_now": int(o.get("waiting_now") or 0),
            "avg_wait_min": _fnum(o.get("avg_wait_min")), "p90_wait_min": p90, "p90_wait_ms": p90 * 60000}), []

    async def _fig_no_show_risk(self, ctx, inp):
        r, w = await self._wt(ctx, inp)
        if r is None:
            return None, [w]
        d = r.data or {}
        deps = [{"department_id": x.get("department_id"), "expected_no_shows": _fnum(x.get("expected_no_shows")),
                 "basis_rate": _fnum(x.get("basis_rate"))} for x in d.get("no_show_risk", [])]
        rate = (d.get("overall") or {}).get("no_show_rate")
        return Figure(key="no_show_risk", label="Expected no-shows (next day)", unit="count", source=_src(r), value={
            "expected_no_shows_total": round(sum(x["expected_no_shows"] for x in deps), 4),
            "no_show_rate": None if rate is None else _fnum(rate), "departments": deps}), []

    async def _fig_stock_alerts(self, ctx, inp):
        r, w = await self._call(ctx, "get_stock_alerts", {"limit": 50})
        if r is None:
            return None, [w]
        d = r.data or {}
        items = [{"drug_id": x.get("drug_id"), "name": x.get("name"), "on_hand": int(x.get("on_hand") or 0),
                  "reorder_level": int(x.get("reorder_level") or 0)} for x in d.get("items", [])][:20]
        return Figure(key="stock_alerts", label="Stock below reorder level", unit="drugs", source=_src(r),
                      value={"count": int(d.get("total", len(items))), "items": items}), []

    async def _fig_platform_health(self, ctx, inp):
        res = await asyncio.gather(*[self._call(ctx, "query_metrics", {"name": n, "window_minutes": 60})
                                     for n in ("failure_rate", "p95_latency", "agent_runs")])
        warns = [w for _, w in res if w]
        if all(r is None for r, _ in res):
            return None, warns
        def rows(i, k):
            r = res[i][0]
            return [] if r is None else [{**x["dims"], "value": x["value"]} for x in (r.data or {}).get("rows", [])]
        fr = [{"service": x.get("service"), "value": x["value"]} for x in rows(0, "")]
        pl = [{"service": x.get("service"), "value": x["value"]} for x in rows(1, "")]
        ar = [{"agent": x.get("agent"), "status": x.get("status"), "value": x["value"]} for x in rows(2, "")]
        return Figure(key="platform_health", label="Platform health (last 60 min)", unit="mixed",
                      source=FigureSource(kind="monitor_query",
                                          ref="query:failure_rate@60m+p95_latency@60m+agent_runs@60m"),
                      value={"failure_rate": fr, "p95_latency_ms": pl, "agent_runs": ar}), warns

    # ------------------------------------------------------------------ narrative
    async def _text(self, ctx: AgentContext, skill: str, figures: list[Figure], sg: Surge, missing: list[str]
                    ) -> tuple[BriefText | None, list[str]]:
        """LLM phrasing with number grounding; strict retry once; None -> caller uses the template (A10)."""
        step = load_step(self.prompt_version, skill, "brief_text")
        system = step["system"].replace("{{", "{").replace("}}", "}")
        user = step["user"].format_map({"figures_json": json.dumps([f.model_dump(mode="json") for f in figures],
                                                                   separators=(",", ":")),
                                        "surge_json": sg.model_dump_json(), "missing": json.dumps(missing)})
        allowed = rules.allowed_numbers(figures, sg)
        warns: list[str] = []
        for attempt in range(2):
            sysm = system + ("\nSTRICT: use only numbers that appear verbatim in the figures; no other numbers."
                             if attempt else "")
            try:
                t = await ctx.structured(BriefText, system=sysm, user=user, max_tokens=step["max_tokens"])
                narrative, recs = getattr(t, "narrative", None), getattr(t, "recommendations", None)
                if not isinstance(narrative, str) or not narrative.strip() or not isinstance(recs, list):
                    raise ValueError("empty model output")
            except AppError as e:
                warns.append(f"llm_error:{e.code}")
                return None, warns
            except Exception:  # noqa: BLE001  (invalid / empty model output)
                continue
            texts = [narrative, *recs]
            if all(rules.numbers_grounded(x, allowed) for x in texts):
                return BriefText(narrative=narrative[:1200], recommendations=[x[:200] for x in recs[:5]]), warns
            if attempt == 0:
                gr.block("ungrounded", "output", self.agent)  # counted once (A10)
        warns.append("narrative_template")
        return None, warns

    @staticmethod
    def _template(figures: list[Figure], sg: Surge) -> tuple[str, list[str]]:
        by = {f.key: f.value for f in figures}
        parts = []
        if "occupancy" in by:
            parts.append(f"Occupancy {round(sg.occupancy_ratio * 100)}%.")
        if "waiting_times" in by:
            w = by["waiting_times"]
            parts.append(f"Waiting: {w['waiting_now']} patients, p90 {round(w['p90_wait_min'], 1):g} min.")
        if "no_show_risk" in by:
            parts.append(f"Expected no-shows {round(by['no_show_risk']['expected_no_shows_total'], 1):g}.")
        if "stock_alerts" in by:
            parts.append(f"{by['stock_alerts']['count']} drugs below reorder level.")
        parts.append(f"Surge: {'yes' if sg.active else 'no'}.")
        return " ".join(parts), (["Review staffing and bed availability."] if sg.active else [])

    # ------------------------------------------------------------------ compose + surge
    async def _compose(self, ctx: AgentContext, inp: ComposeInput) -> SkillOutput:
        missing = list(dict.fromkeys(inp.missing))
        good = [f for f in inp.figures if f.source and f.source.ref]
        if len(good) != len(inp.figures):
            _ = gr.grounding_operations([f.model_dump() for f in inp.figures]).blocked  # counts ungrounded once
            missing += [f.key for f in inp.figures if f not in good and f.key not in missing]
        sg = rules.surge(good)
        txt, warns = await self._text(ctx, "compose_brief", good, sg, missing)
        if txt is not None:
            narrative, recs, src = txt.narrative, txt.recommendations, "model"
        else:
            narrative, recs = self._template(good, sg)
            src = "template"
        if missing and src == "template":
            narrative = f"{narrative} Unavailable: {', '.join(missing)}."[:1200]
        out = ComposeOutput(narrative=narrative, recommendations=recs, surge=sg, figures=good,
                            narrative_source=src, reply=narrative)
        return SkillOutput(result=out.model_dump(mode="json"), reply=narrative, texts=recs, warnings=warns,
                           sources=[Source(kind="query", id=f.source.ref) for f in good])

    async def _surge_check(self, ctx: AgentContext, inp: FigureInput) -> SkillOutput:
        (occ, w1), (wt, w2) = await asyncio.gather(self._fig_occupancy(ctx, inp), self._fig_waiting_times(ctx, inp))
        figs = [f for f in (occ, wt) if f]
        sg = rules.surge(figs)
        recs: list[str] = []
        warns = [*w1, *w2]
        if sg.active:
            txt, w = await self._text(ctx, "surge_check", figs, sg, [k for k, f in (("occupancy", occ), ("waiting_times", wt)) if f is None])
            warns += w
            recs = txt.recommendations if txt is not None and txt.recommendations else self._template(figs, sg)[1]
        reply = ("Surge detected: " + ", ".join(sg.reasons) + ". " + " ".join(recs)) if sg.active else "No surge detected."
        out = SurgeOutput(surge=sg, figures=figs, recommendations=recs, reply=reply)
        return SkillOutput(result=out.model_dump(mode="json"), reply=reply, texts=recs, warnings=warns,
                           sources=[Source(kind="query", id=f.source.ref) for f in figs if f.source])
