"""AUDIT_LOG - append-only.

AD-1.6: mandatory for every security-relevant query/lookup. The stated
ethical requirement is that there is no use of this system without an
auditable trace.

AD-2.6: decision_context carries the confidence value, the threshold in
effect and the path taken, captured AT decision time - those facts cannot be
reconstructed later once configs are superseded.

Append-only is enforced in PostgreSQL by trigger audit_log_append_only
(migration b3f1c2d4e5a6): every UPDATE, DELETE or TRUNCATE is rejected.

reason: the human justification, mandatory for sensitive access (opening a
live stream or an incident clip, disabling a blacklist entry, exporting
data, searching by plate). Enforced by the endpoints that require it.
ip_address: filled automatically from the request context.
"""
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, JSON, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class AuditLog(Base):
    __tablename__ = "audit_log"

    audit_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # nullable: system-initiated events have no human actor
    user_id: Mapped[int | None] = mapped_column(ForeignKey("app_user.user_id"), nullable=True)
    action_type: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    target_table: Mapped[str | None] = mapped_column(String(100), nullable=True)
    target_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    decision_context: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    ip_address: Mapped[str | None] = mapped_column(String(45), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )

    user: Mapped["AppUser | None"] = relationship(back_populates="audit_logs")
