"""VectorStore interface + LocalStore (SQLite + numpy, under .work/rag/) + AzureSearchStore adapter stub."""
from __future__ import annotations

import sqlite3
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

import numpy as np

from common import config


class VectorStore(ABC):
    @abstractmethod
    def reset(self) -> None: ...
    @abstractmethod
    def upsert(self, rows: list[dict[str, Any]]) -> None:
        """rows: id, source_id, title, doc_type, source, url, chunk_index, heading, content, vector(list[float])."""
    @abstractmethod
    def search(self, vector: list[float], k: int, doc_types: list[str] | None = None,
               source_ids: list[str] | None = None) -> list[dict[str, Any]]:
        """Returns rows (no vector) + score (cosine), best first."""
    @abstractmethod
    def count(self) -> int: ...


class LocalStore(VectorStore):
    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path else config.WORK_DIR / "rag" / "kb.db"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.execute("CREATE TABLE IF NOT EXISTS chunks (id TEXT PRIMARY KEY, source_id TEXT, title TEXT, doc_type TEXT,"
                       " source TEXT, url TEXT, chunk_index INT, heading TEXT, content TEXT, vector BLOB)")

    def _db(self):
        return sqlite3.connect(self.path)

    def reset(self) -> None:
        with self._db() as db:
            db.execute("DELETE FROM chunks")

    def upsert(self, rows: list[dict[str, Any]]) -> None:
        with self._db() as db:
            for r in rows:
                db.execute("INSERT OR REPLACE INTO chunks VALUES (?,?,?,?,?,?,?,?,?,?)",
                           (r["id"], r["source_id"], r["title"], r["doc_type"], r["source"], r["url"], r["chunk_index"],
                            r.get("heading"), r["content"], np.asarray(r["vector"], dtype=np.float32).tobytes()))

    def delete_missing(self, source_ids: set[str]) -> None:
        with self._db() as db:
            for (sid,) in db.execute("SELECT DISTINCT source_id FROM chunks").fetchall():
                if sid not in source_ids:
                    db.execute("DELETE FROM chunks WHERE source_id=?", (sid,))

    def count(self) -> int:
        with self._db() as db:
            return db.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]

    def vector_dim(self) -> int | None:
        with self._db() as db:
            row = db.execute("SELECT vector FROM chunks LIMIT 1").fetchone()
        if not row or not row[0]:
            return None
        return len(row[0]) // 4

    def search(self, vector, k, doc_types=None, source_ids=None):
        q = "SELECT id,source_id,title,doc_type,source,url,chunk_index,heading,content,vector FROM chunks"
        cond, args = [], []
        if doc_types:
            cond.append(f"doc_type IN ({','.join('?' * len(doc_types))})")
            args += list(doc_types)
        if source_ids:
            cond.append(f"source_id IN ({','.join('?' * len(source_ids))})")
            args += list(source_ids)
        if cond:
            q += " WHERE " + " AND ".join(cond)
        with self._db() as db:
            rows = db.execute(q, args).fetchall()
        if not rows:
            return []
        mat = np.vstack([np.frombuffer(r[9], dtype=np.float32) for r in rows])
        v = np.asarray(vector, dtype=np.float32)
        if mat.shape[1] != v.shape[0]:
            return []
        sims = (mat @ v) / ((np.linalg.norm(mat, axis=1) * np.linalg.norm(v)) + 1e-9)
        order = sorted(range(len(rows)), key=lambda i: (-float(sims[i]), rows[i][1], rows[i][6]))[:k]
        keys = ["id", "source_id", "title", "doc_type", "source", "url", "chunk_index", "heading", "content"]
        return [dict(zip(keys, rows[i][:9]), score=float(sims[i])) for i in order]


class AzureSearchStore(VectorStore):
    """Adapter stub for Azure AI Search (index SEARCH_INDEX on SEARCH_ENDPOINT). NOT used in this build."""

    def __init__(self, *a: Any, **kw: Any):
        self.endpoint = config.get("SEARCH_ENDPOINT")
        self.index = config.get("SEARCH_INDEX", "hospital-kb")

    def _nope(self):
        raise NotImplementedError("AzureSearchStore is a stub; use LocalStore")

    def reset(self): self._nope()
    def upsert(self, rows): self._nope()
    def search(self, vector, k, doc_types=None, source_ids=None): self._nope()
    def count(self): self._nope()


def default_store() -> VectorStore:
    from agents.base.llm import llm_mode
    return LocalStore(config.WORK_DIR / "rag" / ("kb_fake.db" if llm_mode() == "fake" else "kb.db"))
