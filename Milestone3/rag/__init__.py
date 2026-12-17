"""RAG library: ingest (chunk + embed + local store) and retrieve (cited hits)."""
from rag.retrieve import Citation, RagHit, RagResult, aretrieve, citations_from, retrieve  # noqa: F401
from rag.store import AzureSearchStore, LocalStore, VectorStore  # noqa: F401
