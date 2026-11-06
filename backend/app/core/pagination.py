"""Uniform paging for every list endpoint (spec item 1.3).

    Depends(page_params) -> Page(limit, offset)

limit is 1..MAX_LIMIT (default DEFAULT_LIMIT); a larger value is a 422, not
a silent clamp, so a client can never believe it received everything.
"""
from dataclasses import dataclass

from fastapi import Query

DEFAULT_LIMIT = 50
MAX_LIMIT = 200


@dataclass(frozen=True)
class Page:
    limit: int
    offset: int

    def apply(self, query):
        return query.offset(self.offset).limit(self.limit)


def page_params(
    limit: int = Query(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT, description=f"Page size (1-{MAX_LIMIT})"),
    offset: int = Query(0, ge=0, description="Rows to skip"),
) -> Page:
    return Page(limit=limit, offset=offset)
