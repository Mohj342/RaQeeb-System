"""Blacklist entries + matches.

AD-2.1 is enforced structurally here, not by convention: the unique index
uq_blacklist_gov_plate spans (governorate_code, plate_number) TOGETHER. The
same plate_number legitimately exists in different governorates, so matching
on the number alone would wrongly flag innocent drivers. plate_number is
deliberately NOT given a standalone index - the composite one serves both
uniqueness and the <50ms lookup (AD-2.3), and leaving the single-column index
out removes the temptation to ever query by number alone.
"""
from datetime import datetime

from sqlalchemy import (
    Boolean, CheckConstraint, DateTime, Enum, ForeignKey, Index, Integer, String, Text, func
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.enums import MatchType, VehicleType


class BlacklistEntry(Base):
    __tablename__ = "blacklist_entry"
    __table_args__ = (
        Index(
            "uq_blacklist_gov_plate",
            "governorate_code",
            "plate_number",
            unique=True,
        ),
        CheckConstraint(
            "governorate_code >= 1 AND governorate_code <= 22",
            name="ck_blacklist_governorate_range",
        ),
    )

    blacklist_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    governorate_code: Mapped[int] = mapped_column(
        ForeignKey("governorate.governorate_code"), nullable=False
    )
    plate_number: Mapped[str] = mapped_column(String(6), nullable=False)
    reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    vehicle_type: Mapped[VehicleType | None] = mapped_column(
        Enum(VehicleType, name="vehicle_type", create_type=False), nullable=True
    )
    added_by: Mapped[int | None] = mapped_column(ForeignKey("app_user.user_id"), nullable=True)
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    # latest deactivation time; the full history (with reasons) is the
    # append-only audit_log, target_table='blacklist_entry'
    deactivated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    governorate: Mapped["Governorate"] = relationship(back_populates="blacklist_entries")
    added_by_user: Mapped["AppUser | None"] = relationship(back_populates="blacklist_entries_added")
    matches: Mapped[list["BlacklistMatch"]] = relationship(back_populates="blacklist_entry")


class BlacklistMatch(Base):
    __tablename__ = "blacklist_match"

    match_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    plate_read_id: Mapped[int] = mapped_column(ForeignKey("plate_read.plate_read_id"), nullable=False)
    blacklist_id: Mapped[int] = mapped_column(
        ForeignKey("blacklist_entry.blacklist_id"), nullable=False
    )
    # AD-2.4 - suspected_partial must render visually distinct from confirmed_full
    match_type: Mapped[MatchType] = mapped_column(Enum(MatchType, name="match_type"), nullable=False)
    # AD-2.3 - the <50ms target is measured and stored, not assumed
    match_latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    matched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # AD-2.3 - pushed automatically; the officer never searches manually
    alert_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # alert workflow (spec 2.6): new -> acknowledged -> resolved. The
    # resolution is kept as data for measuring false alarms later.
    alert_status: Mapped[str] = mapped_column(String(20), default="new", server_default="new",
                                              nullable=False, index=True)
    acknowledged_by: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.user_id", name="fk_blacklist_match_ack_user"), nullable=True)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ack_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolved_by: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.user_id", name="fk_blacklist_match_resolved_user"), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolution: Mapped[str | None] = mapped_column(String(20), nullable=True)
    resolution_note: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        CheckConstraint("alert_status IN ('new', 'acknowledged', 'resolved')",
                        name="ck_blacklist_match_alert_status"),
        CheckConstraint("resolution IS NULL OR resolution IN ('true_match', 'false_match', 'unable_to_verify')",
                        name="ck_blacklist_match_resolution"),
    )

    plate_read: Mapped["PlateRead"] = relationship(back_populates="blacklist_matches")
    blacklist_entry: Mapped["BlacklistEntry"] = relationship(back_populates="matches")
