import json
from pathlib import Path

import pytest

from agents.base.llm import FakeEmbeddings
from common import config
from common.errors import GuardrailBlocked
from rag.chunking import chunk_markdown
from rag.ingest import ingest
from rag.retrieve import retrieve
from rag.store import LocalStore

Q = json.loads((Path(__file__).parent.parent / "questions.json").read_text())


def test_chunking():
    text = "## A\n" + "\n\n".join(f"Sentence number {i} is here. " * 8 for i in range(6)) + "\n\n## B\nShort."
    ch = chunk_markdown(text, 800, 100)
    assert all(len(c["text"]) <= 950 for c in ch)
    assert {c["heading"] for c in ch} == {"A", "B"}
    assert [c["chunk_index"] for c in ch] == list(range(len(ch)))


@pytest.fixture()
def fake_store(tmp_path):
    store, emb = LocalStore(tmp_path / "kb.db"), FakeEmbeddings(256)
    info = ingest(config.REPO_ROOT / "data" / "kb", store, emb, recreate=True)
    assert info["documents"] >= 12 and info["chunks"] > info["documents"]
    return store, emb


def test_retrieve_with_fakes_and_filters(fake_store):
    store, emb = fake_store
    r = retrieve("warfarin and ibuprofen interaction bleeding", 4, agent="pharmacy_safety", store=store, embedder=emb)
    assert not r.empty and r.hits[0].source_id in ("kb-di-001",) and r.citations[0].url.startswith("https://")
    assert all(h.doc_type == "di" for h in r.hits)
    with pytest.raises(GuardrailBlocked):
        retrieve("x", 4, {"doc_types": ["lab"]}, agent="pharmacy_safety", store=store, embedder=emb)
    assert retrieve("zzzz qqqq", 4, store=store, embedder=emb, min_score=0.99).empty


def test_retrieve_real_ten_questions():
    """Real embeddings, store built by `python -m rag.ingest --recreate`."""
    if config.get("LLM_MODE") == "fake" or not config.get("AOAI_API_KEY"):
        pytest.skip("needs Azure OpenAI")
    ok = 0
    for q in Q:
        r = retrieve(q["question"], 4, agent=q["agent"])
        assert not r.empty and r.citations
        ok += q["expected_source_id"] in {h.source_id for h in r.hits}
    assert ok >= 9
