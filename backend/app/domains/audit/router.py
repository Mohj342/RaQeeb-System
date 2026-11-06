"""Append-only audit log (AD-1.6) - query and export (spec item 1.4).

rbac_matrix.md row: Access audit log - super_admin ONLY.

GET /audit/             filtered, paged list (newest first)
GET /audit/export.csv   same filters, CSV download. The export is itself
                        an audited event ("audit_export"), with the filters
                        used, the row count and a mandatory reason.
"""
import csv
import io
import json
from datetime import datetime

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.core.audit import required_reason_query, write_audit_log
from app.core.database import get_db
from app.core.pagination import Page, page_params
from app.core.rbac import require_roles
from app.models.audit import AuditLog
from app.models.enums import UserRole
from app.models.organization import AppUser

router = APIRouter(prefix="/audit", tags=["audit"])

EXPORT_MAX_ROWS = 100_000


class AuditFilters:
    def __init__(
        self,
        user_id: int | None = Query(None, description="Actor user id"),
        action_type: str | None = Query(None, max_length=100, description="Exact event name, e.g. live_stream_open"),
        target_table: str | None = Query(None, max_length=100),
        since: datetime | None = Query(None, description="ISO-8601, inclusive"),
        until: datetime | None = Query(None, description="ISO-8601, exclusive"),
    ):
        self.user_id = user_id
        self.action_type = action_type
        self.target_table = target_table
        self.since = since
        self.until = until

    def apply(self, q):
        if self.user_id is not None:
            q = q.filter(AuditLog.user_id == self.user_id)
        if self.action_type:
            q = q.filter(AuditLog.action_type == self.action_type)
        if self.target_table:
            q = q.filter(AuditLog.target_table == self.target_table)
        if self.since is not None:
            q = q.filter(AuditLog.created_at >= self.since)
        if self.until is not None:
            q = q.filter(AuditLog.created_at < self.until)
        return q.order_by(AuditLog.created_at.desc(), AuditLog.audit_id.desc())

    def as_dict(self) -> dict:
        return {
            "user_id": self.user_id,
            "action_type": self.action_type,
            "target_table": self.target_table,
            "since": self.since.isoformat() if self.since else None,
            "until": self.until.isoformat() if self.until else None,
        }


def _row(r: AuditLog) -> dict:
    return {
        "audit_id": r.audit_id,
        "user_id": r.user_id,
        "action_type": r.action_type,
        "target_table": r.target_table,
        "target_id": r.target_id,
        "reason": r.reason,
        "ip_address": r.ip_address,
        "decision_context": r.decision_context,
        "created_at": r.created_at.isoformat() if r.created_at else None,
    }


@router.get("/")
def list_audit_log(
    filters: AuditFilters = Depends(),
    page: Page = Depends(page_params),
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(UserRole.SUPER_ADMIN)),
):
    rows = page.apply(filters.apply(db.query(AuditLog))).all()
    return [_row(r) for r in rows]


CSV_COLUMNS = ["audit_id", "created_at", "user_id", "action_type", "target_table",
               "target_id", "reason", "ip_address", "decision_context"]


def _csv_safe(value) -> str:
    """Neutralise spreadsheet formula injection: a cell starting with
    = + - @ (or a tab/CR) is prefixed with a quote so Excel shows it as
    text instead of evaluating it."""
    s = "" if value is None else str(value)
    return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") else s


@router.get("/export.csv")
def export_audit_log(
    reason: str = Depends(required_reason_query),
    filters: AuditFilters = Depends(),
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(UserRole.SUPER_ADMIN)),
):
    rows = filters.apply(db.query(AuditLog)).limit(EXPORT_MAX_ROWS).all()

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(CSV_COLUMNS)
    for r in rows:
        d = _row(r)
        d["decision_context"] = json.dumps(d["decision_context"], ensure_ascii=False) if d["decision_context"] else ""
        writer.writerow([_csv_safe(d[c]) for c in CSV_COLUMNS])

    # the export is written to the log AFTER the rows are read, so it never
    # appears in its own file
    write_audit_log(db, current_user.user_id, "audit_export", target_table="audit_log",
                    decision_context={"filters": filters.as_dict(), "row_count": len(rows),
                                      "truncated": len(rows) == EXPORT_MAX_ROWS},
                    reason=reason)
    db.commit()

    # UTF-8 BOM so Excel opens Arabic reasons correctly
    return Response(
        content="﻿" + buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="audit_log.csv"'},
    )
