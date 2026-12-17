"""retrieve(query, k, filters) -> RagResult with citations (source, title, section). Span rag.retrieve."""
from __future__ import annotations

import hashlib
import time
from collections.abc import Iterable
from typing import Any

from pydantic import BaseModel, Field

from common import config, metrics
from common import logging as shlog
from common.telemetry import start_span
from guardrails import NO_KB_ANSWER, block, norm, screen_injection
from rag.store import VectorStore, default_store

log = shlog.get_logger("rag")
AGENT_DOC_TYPES = {"concierge": ["faq", "visit", "tariff"], "triage": ["triage"], "lab_results": ["lab"],
                   "pharmacy_safety": ["di"], "billing_insurance": ["tariff"]}


class Citation(BaseModel):
    source_id: str
    title: str
    url: str
    section: str | None = None


class RagHit(BaseModel):
    source_id: str
    title: str
    doc_type: str
    url: str
    chunk_id: str
    heading: str | None = None
    text: str
    score: float


class RagResult(BaseModel):
    hits: list[RagHit] = Field(default_factory=list)
    k: int = 4
    empty: bool = True
    query_hash: str = ""
    latency_ms: int = 0
    answer_if_empty: str = NO_KB_ANSWER

    @property
    def citations(self) -> list[Citation]:
        return citations_from(self.hits)


def citations_from(hits: list[RagHit], used_source_ids: Iterable[str] | None = None) -> list[Citation]:
    used = set(used_source_ids) if used_source_ids is not None else None
    out: dict[str, Citation] = {}
    for h in hits:
        if h.source_id not in out and (used is None or h.source_id in used):
            out[h.source_id] = Citation(source_id=h.source_id, title=h.title, url=h.url, section=h.heading)
    return list(out.values())


def render_hit(h: RagHit) -> str:
    """Prompt form (05 5.4 rule 3): chunk text screened as tool text and wrapped in <data>."""
    safe = screen_injection(h.text, mode="tool").text
    return f'<data source_id="{h.source_id}" title="{h.title}">{safe}</data>'


def retrieve(query: str, k: int | None = None, filters: dict[str, Any] | None = None, *, agent: str | None = None,
             store: VectorStore | None = None, embedder: Any = None, min_score: float | None = None) -> RagResult:
    """filters: {"doc_types": [...], "source_ids": [...]}. When `agent` is given its doc_types are enforced
    (violation -> GuardrailBlocked rule tool_not_allowed) and used as default filter."""
    from agents.base.llm import FakeEmbeddings, get_embedder
    k = k or config.get_int("RAG_TOP_K", 4)
    filters = dict(filters or {})
    if agent:
        allowed = AGENT_DOC_TYPES.get(agent)
        if allowed is None:
            block("tool_not_allowed", "tool", agent).raise_if_blocked()
        want = filters.get("doc_types") or allowed
        if any(d not in allowed for d in want):
            block("tool_not_allowed", "tool", agent).raise_if_blocked()
        filters["doc_types"] = want
    store = store or default_store()
    if hasattr(store, "count") and store.count() == 0:
        metrics.record_rag_query(agent or "system", empty=True, latency_ms=0.0)
        return RagResult(hits=[], k=k, empty=True, query_hash="", latency_ms=0)
    if embedder is None:
        store_dim = store.vector_dim() if hasattr(store, "vector_dim") else None
        embedder = FakeEmbeddings(256) if store_dim == 256 else get_embedder()
    qh = hashlib.sha256(norm(query).encode()).hexdigest()[:12]
    thr = config.get_float("RAG_MIN_SCORE", 0.25) if min_score is None else min_score
    t0 = time.perf_counter()
    with start_span("rag.retrieve", {"index": "local-kb", "k": k}) as span:
        vec = embedder.embed([query], agent=agent or "system")[0]
        rows = store.search(vec, k, filters.get("doc_types"), filters.get("source_ids"))
        hits = [RagHit(source_id=r["source_id"], title=r["title"], doc_type=r["doc_type"], url=r["url"], chunk_id=r["id"],
                       heading=r["heading"], text=r["content"], score=r["score"]) for r in rows if r["score"] >= thr]
        ms = int((time.perf_counter() - t0) * 1000)
        span.set_attribute("hits", len(hits))
        span.set_attribute("latency_ms", ms)
    metrics.record_rag_query(agent or "system", empty=not hits, latency_ms=float(ms))
    if not hits:
        log.info("rag.empty", agent=agent or "system", status="empty")
    return RagResult(hits=hits, k=k, empty=not hits, query_hash=qh, latency_ms=ms)


async def aretrieve(query: str, k: int | None = None, filters: dict[str, Any] | None = None, **kw: Any) -> RagResult:
    import asyncio
    return await asyncio.to_thread(lambda: retrieve(query, k, filters, **kw))
