"""audit_log.reason, login_attempt table, append-only trigger on audit_log

Spec items 1.2 and 1.4 (05-11-2026):
  - audit_log.reason: mandatory justification for sensitive access.
  - login_attempt: per-username / per-IP login throttling that survives a
    restart.
  - trigger audit_log_append_only: PostgreSQL rejects every UPDATE, DELETE
    and TRUNCATE on audit_log (AD-1.6 enforced by the database, not only by
    the application).

Limitation (documented, not hidden): a PostgreSQL superuser can still
disable triggers. The deployment must run the API under a non-superuser
role; this trigger protects against the application role and against
accidental or scripted edits.

Revision ID: b3f1c2d4e5a6
Revises: 7a67e5d9c996
Create Date: 2026-11-05 19:45:00
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "b3f1c2d4e5a6"
down_revision: Union[str, None] = "7a67e5d9c996"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

APPEND_ONLY_FUNCTION = """
CREATE OR REPLACE FUNCTION audit_log_reject_change() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'audit_log is append-only: % is not allowed', TG_OP
        USING ERRCODE = 'insufficient_privilege';
END;
$$ LANGUAGE plpgsql;
"""


def upgrade() -> None:
    op.add_column("audit_log", sa.Column("reason", sa.Text(), nullable=True))

    op.create_table(
        "login_attempt",
        sa.Column("attempt_id", sa.Integer(), primary_key=True),
        sa.Column("username", sa.String(length=100), nullable=False),
        sa.Column("ip_address", sa.String(length=45), nullable=True),
        sa.Column("outcome", sa.String(length=10), nullable=False),
        sa.Column("attempted_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_login_attempt_username", "login_attempt", ["username"])
    op.create_index("ix_login_attempt_ip_address", "login_attempt", ["ip_address"])
    op.create_index("ix_login_attempt_attempted_at", "login_attempt", ["attempted_at"])

    if op.get_bind().dialect.name == "postgresql":
        op.execute(APPEND_ONLY_FUNCTION)
        op.execute(
            "CREATE TRIGGER audit_log_append_only "
            "BEFORE UPDATE OR DELETE ON audit_log "
            "FOR EACH ROW EXECUTE FUNCTION audit_log_reject_change();"
        )
        op.execute(
            "CREATE TRIGGER audit_log_no_truncate "
            "BEFORE TRUNCATE ON audit_log "
            "FOR EACH STATEMENT EXECUTE FUNCTION audit_log_reject_change();"
        )


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP TRIGGER IF EXISTS audit_log_no_truncate ON audit_log;")
        op.execute("DROP TRIGGER IF EXISTS audit_log_append_only ON audit_log;")
        op.execute("DROP FUNCTION IF EXISTS audit_log_reject_change();")

    op.drop_index("ix_login_attempt_attempted_at", table_name="login_attempt")
    op.drop_index("ix_login_attempt_ip_address", table_name="login_attempt")
    op.drop_index("ix_login_attempt_username", table_name="login_attempt")
    op.drop_table("login_attempt")

    op.drop_column("audit_log", "reason")
