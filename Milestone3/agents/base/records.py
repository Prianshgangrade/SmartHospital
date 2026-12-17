"""Statement/RecordRef (06 5.0): one fact + the records it is taken from. Shared by clinical_docs and lab_results."""
from pydantic import BaseModel, ConfigDict, Field


class _M(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RecordRef(_M):
    type: str
    id: str


class Statement(_M):
    text: str = Field(min_length=1, max_length=400)
    source_refs: list[RecordRef] = Field(min_length=1)


def to_guard_statements(statements: list[Statement]) -> list[dict]:
    """Form read by guardrails.grounding_check: source_refs are plain ids."""
    return [{"text": s.text, "source_refs": [r.id for r in s.source_refs]} for s in statements]


def refs_ok(statements: list[Statement], allowed: set[tuple[str, str]]) -> bool:
    return all(s.source_refs and all((r.type, r.id) in allowed for r in s.source_refs) for s in statements)
