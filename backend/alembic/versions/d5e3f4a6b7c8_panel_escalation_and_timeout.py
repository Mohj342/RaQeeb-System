"""phase 3 - panel escalation chain and reviewer timeout replacement

Spec item 3.2 (05-11-2026):
  - review_panel.plate_read_id was UNIQUE (one panel per read), which made
    "escalation creates a new panel at the next tier" impossible. The
    unique constraint becomes a plain index; parent_panel_id links an
    escalated panel to the one it came from, and level counts the steps.
  - panel_assignment.replaced_at / replaced_reason: a reviewer who did not
    answer within the deadline is replaced by another reviewer of the same
    tier; the original assignment is kept (never deleted) and marked.

Downgrade note: restoring the UNIQUE constraint fails if escalated child
panels exist (two panels for one read). That is intended - the downgrade
must not silently delete review history.

Revision ID: d5e3f4a6b7c8
Revises: c4d2e3f5a6b7
Create Date: 2026-11-05 20:20:00
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "d5e3f4a6b7c8"
down_revision: Union[str, None] = "c4d2e3f5a6b7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_constraint("review_panel_plate_read_id_key", "review_panel", type_="unique")
    op.create_index("ix_review_panel_plate_read_id", "review_panel", ["plate_read_id"])
    op.add_column("review_panel", sa.Column("parent_panel_id", sa.Integer(), nullable=True))
    op.add_column("review_panel", sa.Column("level", sa.Integer(), server_default="1", nullable=False))
    op.create_foreign_key("fk_review_panel_parent", "review_panel", "review_panel",
                          ["parent_panel_id"], ["panel_id"])

    op.add_column("panel_assignment", sa.Column("replaced_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("panel_assignment", sa.Column("replaced_reason", sa.String(length=50), nullable=True))


def downgrade() -> None:
    op.drop_column("panel_assignment", "replaced_reason")
    op.drop_column("panel_assignment", "replaced_at")

    op.drop_constraint("fk_review_panel_parent", "review_panel", type_="foreignkey")
    op.drop_column("review_panel", "level")
    op.drop_column("review_panel", "parent_panel_id")
    op.drop_index("ix_review_panel_plate_read_id", table_name="review_panel")
    op.create_unique_constraint("review_panel_plate_read_id_key", "review_panel", ["plate_read_id"])
