"""Thin alias of agents.base.llm (06 1.4 names this module common/llm.py)."""
from agents.base.llm import (  # noqa: F401
                             LLM,
                             Embedder,
                             FakeEmbeddings,
                             FakeLLM,
                             StructuredCall,
                             get_embedder,
                             get_llm,
                             llm_mode,
)
