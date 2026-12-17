"""Pagination per 02 section 0.4: query page/page_size -> {"items","page","page_size","total"}."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session


class PageParams:
    def __init__(self, page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100)):
        self.page, self.page_size = page, page_size


def paginate(session: Session, stmt: Any, params: PageParams, serialize: Callable[[Any], Any] = lambda x: x) -> dict:
    """stmt = select(Model).where(...).order_by(...)  (ORM entity select)."""
    total = session.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
    rows = session.scalars(stmt.limit(params.page_size).offset((params.page - 1) * params.page_size)).all()
    return {"items": [serialize(r) for r in rows], "page": params.page, "page_size": params.page_size,
            "total": total}
