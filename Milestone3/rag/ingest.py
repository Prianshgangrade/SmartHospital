"""python -m rag.ingest [--path data/kb] [--recreate]: chunk (800/100), embed (EMBED_DEPLOYMENT), store locally."""
from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

from agents.base.llm import get_embedder
from common import config
from rag.chunking import chunk_markdown, parse_front_matter
from rag.store import VectorStore, default_store

REQUIRED = ("source_id", "title", "doc_type", "source", "url")


def load_docs(path: Path) -> list[tuple[dict[str, str], str]]:
    docs = []
    for f in sorted(path.glob("*.md")):
        meta, body = parse_front_matter(f.read_text(encoding="utf-8"))
        missing = [k for k in REQUIRED if not meta.get(k)]
        if missing:
            raise ValueError(f"{f.name}: missing front matter {missing}")
        docs.append((meta, body))
    return docs


def ingest(path: str | Path | None = None, store: VectorStore | None = None, embedder: Any = None,
           recreate: bool = False) -> dict[str, int]:
    path = Path(path) if path else config.REPO_ROOT / "data" / "kb"
    store = store or default_store()
    embedder = embedder or get_embedder()
    if recreate:
        store.reset()
    docs = load_docs(path)
    rows: list[dict[str, Any]] = []
    for meta, body in docs:
        for c in chunk_markdown(body, 800, 100):
            rows.append({"id": f"{meta['source_id']}-{c['chunk_index']:03d}", "source_id": meta["source_id"],
                         "title": meta["title"], "doc_type": meta["doc_type"], "source": meta["source"],
                         "url": meta["url"], "chunk_index": c["chunk_index"], "heading": c["heading"],
                         "content": c["text"]})
    vecs = embedder.embed([f"{r['title']}\n{r['heading'] or ''}\n{r['content']}" for r in rows], agent="system")
    for r, v in zip(rows, vecs):
        r["vector"] = v
    store.upsert(rows)
    if hasattr(store, "delete_missing"):
        store.delete_missing({m["source_id"] for m, _ in docs})
    return {"documents": len(docs), "chunks": len(rows)}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--path", default=None)
    ap.add_argument("--recreate", action="store_true")
    a = ap.parse_args()
    print(ingest(a.path, recreate=a.recreate))
