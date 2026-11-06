"""phase 2 - zone activation, camera heartbeat, blacklist alert workflow

Spec items 2.2, 2.3, 2.5, 2.6 (05-11-2026):
  - zone.is_active: zones are deactivated, never deleted.
  - camera.last_heartbeat_at / last_frame_at: connection status reported by
    the edge node through POST /edge/heartbeat.
  - blacklist_entry.deactivated_at: when the entry was last disabled (the
    full history, with reasons, lives in the append-only audit_log).
  - blacklist_match alert workflow: new -> acknowledged -> resolved, with
    who/when/note for each step and the resolution outcome
    (true_match | false_match | unable_to_verify) kept as data for measuring
    false alarms later.

Statuses are strings with CHECK constraints (not PostgreSQL ENUM types) so
the migration and its downgrade stay simple and reversible.

Revision ID: c4d2e3f5a6b7
Revises: b3f1c2d4e5a6
Create Date: 2026-11-05 20:00:00
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "c4d2e3f5a6b7"
down_revision: Union[str, None] = "b3f1c2d4e5a6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("zone", sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False))

    op.add_column("camera", sa.Column("last_heartbeat_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("camera", sa.Column("last_frame_at", sa.DateTime(timezone=True), nullable=True))

    op.add_column("blacklist_entry", sa.Column("deactivated_at", sa.DateTime(timezone=True), nullable=True))

    with op.batch_alter_table("blacklist_match") as b:
        b.add_column(sa.Column("alert_status", sa.String(length=20), server_default="new", nullable=False))
        b.add_column(sa.Column("acknowledged_by", sa.Integer(), nullable=True))
        b.add_column(sa.Column("acknowledged_at", sa.DateTime(timezone=True), nullable=True))
        b.add_column(sa.Column("ack_note", sa.Text(), nullable=True))
        b.add_column(sa.Column("resolved_by", sa.Integer(), nullable=True))
        b.add_column(sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True))
        b.add_column(sa.Column("resolution", sa.String(length=20), nullable=True))
        b.add_column(sa.Column("resolution_note", sa.Text(), nullable=True))
        b.create_foreign_key("fk_blacklist_match_ack_user", "app_user", ["acknowledged_by"], ["user_id"])
        b.create_foreign_key("fk_blacklist_match_resolved_user", "app_user", ["resolved_by"], ["user_id"])
        b.create_check_constraint(
            "ck_blacklist_match_alert_status", "alert_status IN ('new', 'acknowledged', 'resolved')")
        b.create_check_constraint(
            "ck_blacklist_match_resolution",
            "resolution IS NULL OR resolution IN ('true_match', 'false_match', 'unable_to_verify')")
    op.create_index("ix_blacklist_match_alert_status", "blacklist_match", ["alert_status"])


def downgrade() -> None:
    op.drop_index("ix_blacklist_match_alert_status", table_name="blacklist_match")
    with op.batch_alter_table("blacklist_match") as b:
        b.drop_constraint("ck_blacklist_match_resolution", type_="check")
        b.drop_constraint("ck_blacklist_match_alert_status", type_="check")
        b.drop_constraint("fk_blacklist_match_resolved_user", type_="foreignkey")
        b.drop_constraint("fk_blacklist_match_ack_user", type_="foreignkey")
        for col in ("resolution_note", "resolution", "resolved_at", "resolved_by",
                    "ack_note", "acknowledged_at", "acknowledged_by", "alert_status"):
            b.drop_column(col)

    op.drop_column("blacklist_entry", "deactivated_at")
    op.drop_column("camera", "last_frame_at")
    op.drop_column("camera", "last_heartbeat_at")
    op.drop_column("zone", "is_active")
