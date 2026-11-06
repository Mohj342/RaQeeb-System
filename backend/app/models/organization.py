"""Organization / auth entities: ZONE, GOVERNORATE, APP_USER."""
from datetime import datetime

from sqlalchemy import (
    Boolean, CheckConstraint, DateTime, Enum, ForeignKey, Integer, String, func, true
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.enums import UserRole


class Zone(Base):
    __tablename__ = "zone"

    zone_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name_ar: Mapped[str] = mapped_column(String(150), nullable=False)
    region: Mapped[str] = mapped_column(String(150), nullable=False)
    # deactivated, never deleted (spec 2.2)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true(), nullable=False)

    users: Mapped[list["AppUser"]] = relationship(back_populates="zone")
    cameras: Mapped[list["Camera"]] = relationship(back_populates="zone")
    violations: Mapped[list["Violation"]] = relationship(back_populates="zone")


class Governorate(Base):
    """AD-2.2 - governorate_code is a LABELED field constrained to 1..22.

    The check constraint is the real range, not merely "1-6 digits": without
    it the schema would silently accept impossible governorate values.
    """
    __tablename__ = "governorate"
    __table_args__ = (
        CheckConstraint(
            "governorate_code >= 1 AND governorate_code <= 22",
            name="ck_governorate_code_range",
        ),
    )

    governorate_code: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    name_ar: Mapped[str] = mapped_column(String(150), nullable=False)

    blacklist_entries: Mapped[list["BlacklistEntry"]] = relationship(back_populates="governorate")
    plate_reads: Mapped[list["PlateRead"]] = relationship(back_populates="governorate")


class AppUser(Base):
    __tablename__ = "app_user"

    user_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(100), unique=True, nullable=False, index=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[UserRole] = mapped_column(Enum(UserRole, name="user_role"), nullable=False)
    zone_id: Mapped[int | None] = mapped_column(ForeignKey("zone.zone_id"), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    zone: Mapped["Zone | None"] = relationship(back_populates="users")
    blacklist_entries_added: Mapped[list["BlacklistEntry"]] = relationship(back_populates="added_by_user")
    panel_assignments: Mapped[list["PanelAssignment"]] = relationship(back_populates="reviewer")
    audit_logs: Mapped[list["AuditLog"]] = relationship(back_populates="user")
