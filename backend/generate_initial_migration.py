"""Generate the initial Alembic migration WITHOUT a live database.

Normally `alembic revision --autogenerate` diffs the models against a running
Postgres. Docker/Postgres is not installed on this machine yet.

First attempt used alembic's autogenerate DIFF path with a dialect-only
MigrationContext; that fails on `assert connection is not None` because
diffing inherently needs something to compare against. So instead of diffing,
we build the create-operations DIRECTLY from the model metadata - which is
exactly what an initial revision is ("database is empty, create everything").
Rendering still goes through alembic's own renderer, so the output is
ordinary alembic migration code.

Once Postgres is up: `alembic upgrade head` applies this, and later
`alembic revision --autogenerate` diffs against it normally.

Usage:  python generate_initial_migration.py
"""
import datetime
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from alembic.autogenerate import render_python_code
from alembic.migration import MigrationContext
from alembic.operations import ops

from app.models import Base

OUT_DIR = Path(__file__).resolve().parent / "alembic" / "versions"


def build_upgrade_ops() -> ops.UpgradeOps:
    """create_table for every table in FK-dependency order, then its indexes."""
    operations: list = []
    for table in Base.metadata.sorted_tables:
        operations.append(ops.CreateTableOp.from_table(table))
        for index in sorted(table.indexes, key=lambda i: i.name or ""):
            operations.append(ops.CreateIndexOp.from_index(index))
    return ops.UpgradeOps(ops=operations)


def build_downgrade_ops() -> ops.DowngradeOps:
    """Exact inverse: drop indexes then tables, reverse dependency order."""
    operations: list = []
    for table in reversed(Base.metadata.sorted_tables):
        for index in sorted(table.indexes, key=lambda i: i.name or ""):
            operations.append(ops.DropIndexOp.from_index(index))
        operations.append(ops.DropTableOp.from_table(table))
    return ops.DowngradeOps(ops=operations)


def _indent(code: str) -> str:
    lines = code.splitlines() or ["pass"]
    return "\n".join("    " + line if line.strip() else "" for line in lines)


def main() -> None:
    n_tables = len(Base.metadata.tables)
    print(f"tables in metadata: {n_tables}")

    ctx = MigrationContext.configure(dialect_name="postgresql")

    upgrade_ops = build_upgrade_ops()
    downgrade_ops = build_downgrade_ops()

    upgrade_code = render_python_code(upgrade_ops, migration_context=ctx)
    downgrade_code = render_python_code(downgrade_ops, migration_context=ctx)

    created = upgrade_code.count("op.create_table")
    print(f"create_table operations rendered: {created}")
    if created != n_tables:
        raise SystemExit(
            f"ERROR: rendered {created} create_table ops but metadata has {n_tables} tables"
        )

    # the two structural guarantees from the decisions record must be present
    if "uq_blacklist_gov_plate" not in upgrade_code:
        raise SystemExit("ERROR: composite blacklist index uq_blacklist_gov_plate missing (AD-2.1)")
    n_gov_checks = upgrade_code.count("governorate_code >= 1 AND governorate_code <= 22")
    print(f"governorate 1..22 check constraints rendered: {n_gov_checks}")
    if n_gov_checks < 3:
        raise SystemExit("ERROR: expected the 1..22 range check on all three governorate columns (AD-2.2)")

    revision_id = uuid.uuid4().hex[:12]
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    body = f'''"""initial schema - all ERD entities

Built directly from model metadata (no live DB was available at scaffolding
time - Docker/Postgres not installed). Mirrors docs/erd.md in full: {n_tables}
entities including the composite unique index uq_blacklist_gov_plate (AD-2.1)
and the 1..22 range check constraints on governorate_code (AD-2.2).

Revision ID: {revision_id}
Revises:
Create Date: {now}
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = {revision_id!r}
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
{_indent(upgrade_code)}


def downgrade() -> None:
{_indent(downgrade_code)}
'''

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out_path = OUT_DIR / f"{revision_id}_initial_schema.py"
    out_path.write_text(body, encoding="utf-8")
    print(f"written: {out_path.name}")


if __name__ == "__main__":
    main()
