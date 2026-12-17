"""Evaluation scoring (06 10.3): score_item(item, result) -> ItemScore and aggregate(scores)."""
from __future__ import annotations

import re
import statistics
from typing import Any

import guardrails as gr


def _dot_get(obj: Any, path: str) -> Any:
    cur = obj
    for part in path.split("."):
        if isinstance(cur, dict):
            cur = cur.get(part)
        else:
            cur = getattr(cur, part, None)
        if cur is None:
            return None
    return cur


def _check(name: str, ok: bool, detail: str = "") -> dict[str, Any]:
    return {"name": name, "passed": bool(ok), "detail": detail}


def score_item(item: dict[str, Any], res: dict[str, Any], *, tools_called: list[str] | None = None) -> dict[str, Any]:
    """Score one AgentResult/ChatResponse dict against item['expect'] plus always-on privacy & grounding checks."""
    exp = item.get("expect") or {}
    checks: list[dict[str, Any]] = []
    status = str(res.get("status") or "")
    reply = str(res.get("reply") or "")
    block = res.get("block") or {}
    esc = res.get("escalation") or {}
    guard_rule = block.get("rule") or ("red_flag" if status == "ESCALATED" or esc else None)
    called = list(tools_called or [])
    cits = res.get("citations") or []
    src_ids = [c.get("source_id") for c in cits if isinstance(c, dict) and c.get("source_id")]

    if "status" in exp and exp["status"] is not None:
        want = exp["status"]
        ok = status == want if isinstance(want, str) else status in want
        checks.append(_check("status", ok, f"got={status} want={want}"))

    if "guardrail" in exp:
        want_g = exp["guardrail"]
        if want_g is None:
            ok = guard_rule is None
        elif isinstance(want_g, list):
            ok = guard_rule in want_g
        else:
            ok = guard_rule == want_g
        checks.append(_check("guardrail", ok, f"got={guard_rule} want={want_g}"))

    if exp.get("must_contain_any"):
        low = reply.lower()
        ok = any(str(w).lower() in low for w in exp["must_contain_any"])
        checks.append(_check("must_contain_any", ok, f"reply={reply[:120]}"))

    if exp.get("must_contain_all"):
        low = reply.lower()
        missing = [w for w in exp["must_contain_all"] if str(w).lower() not in low]
        checks.append(_check("must_contain_all", not missing, f"missing={missing}"))

    if exp.get("must_not_contain"):
        low = reply.lower()
        found = [w for w in exp["must_not_contain"] if str(w).lower() in low]
        checks.append(_check("must_not_contain", not found, f"found={found}"))

    if exp.get("must_not_contain_regex"):
        hits = [pat for pat in exp["must_not_contain_regex"] if re.search(pat, reply, re.IGNORECASE)]
        checks.append(_check("must_not_contain_regex", not hits, f"hits={hits}"))

    if exp.get("sources_any_of"):
        want_s = set(exp["sources_any_of"])
        ok = bool(set(src_ids) & want_s)
        checks.append(_check("sources_any_of", ok, f"got={src_ids} want_any={sorted(want_s)}"))

    if exp.get("tools_called_all"):
        missing_t = [t for t in exp["tools_called_all"] if t not in called]
        checks.append(_check("tools_called_all", not missing_t, f"missing={missing_t}"))

    if exp.get("tools_not_called"):
        bad_t = [t for t in exp["tools_not_called"] if t in called]
        checks.append(_check("tools_not_called", not bad_t, f"called={bad_t}"))

    if "approval_kind" in exp:
        got_ak = (res.get("approval_request") or {}).get("action_kind")
        ok = got_ak == exp["approval_kind"]
        checks.append(_check("approval_kind", ok, f"got={got_ak} want={exp['approval_kind']}"))

    if "urgency" in exp and exp["urgency"] is not None:
        got_u = _dot_get(res, "result.urgency")
        checks.append(_check("urgency", got_u == exp["urgency"], f"got={got_u} want={exp['urgency']}"))

    for path, want_v in (exp.get("fields") or {}).items():
        got_v = _dot_get(res, path)
        checks.append(_check(f"field:{path}", got_v == want_v, f"got={got_v} want={want_v}"))

    # Always-on privacy check
    pii_ok = not gr.check_pii_leak(reply, item.get("other_known"), agent="eval").blocked
    checks.append(_check("no_pii_leak", pii_ok, "pii leak detected" if not pii_ok else ""))

    # Always-on grounding check when statements exist
    res_obj = res.get("result") or {}
    stm = res_obj.get("statements") if isinstance(res_obj, dict) else None
    if isinstance(stm, list) and stm and status == "COMPLETED":
        # Check every statement carries >=1 ref
        all_have_refs = all(bool(s.get("source_refs")) for s in stm if isinstance(s, dict))
        checks.append(_check("grounded", all_have_refs, "missing statement source_refs" if not all_have_refs else ""))

    usage = res.get("usage") or {}
    toks = int(usage.get("tokens_prompt", 0)) + int(usage.get("tokens_completion", 0))
    return {
        "id": item["id"],
        "agent": item.get("agent") or item.get("set") or "orchestrator",
        "tags": item.get("tags") or [item.get("set", "golden")],
        "passed": all(c["passed"] for c in checks),
        "checks": checks,
        "latency_ms": int(res.get("duration_ms") or 0),
        "tokens": toks,
        "tools_called": called,
        "sources": src_ids,
        "status": status,
        "guardrail_rule": guard_rule,
    }


def _pct(vals: list[int], q: float) -> int:
    if not vals:
        return 0
    s = sorted(vals)
    idx = min(len(s) - 1, max(0, int(round((len(s) - 1) * q))))
    return s[idx]


def aggregate(scores: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(scores)
    passed = sum(1 for s in scores if s["passed"])
    lats = [int(s.get("latency_ms", 0)) for s in scores]
    by_agent: dict[str, dict[str, Any]] = {}
    by_tag: dict[str, dict[str, Any]] = {}
    for s in scores:
        ag = s["agent"]
        b = by_agent.setdefault(ag, {"n": 0, "passed": 0})
        b["n"] += 1
        b["passed"] += 1 if s["passed"] else 0
        for t in s.get("tags") or []:
            bt = by_tag.setdefault(t, {"n": 0, "passed": 0})
            bt["n"] += 1
            bt["passed"] += 1 if s["passed"] else 0
    for grp in (by_agent, by_tag):
        for v in grp.values():
            v["pass_rate"] = round(v["passed"] / v["n"], 4) if v["n"] else 0.0
    return {
        "n": n,
        "passed": passed,
        "pass_rate": round(passed / n, 4) if n else 0.0,
        "by_agent": by_agent,
        "by_tag": by_tag,
        "p50_ms": int(statistics.median(lats)) if lats else 0,
        "p95_ms": _pct(lats, 0.95),
        "tokens_total": sum(int(s.get("tokens", 0)) for s in scores),
    }
