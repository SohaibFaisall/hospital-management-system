"""audit_log.recorded_at: when the entry was chained, to measure audit lag

Revision ID: d4a9e6b15c83
Revises: c3d8f1a47b52
Create Date: 2026-12-22 09:00:00

Entries that exist already were chained in the request that caused them, so their
recorded_at is set to their occurred_at (a lag of zero).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d4a9e6b15c83"
down_revision: str | None = "c3d8f1a47b52"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("audit_log", sa.Column("recorded_at", sa.DateTime(), nullable=True))
    postgres = op.get_bind().dialect.name == "postgresql"
    if postgres:  # the append-only trigger would refuse the backfill
        op.execute("ALTER TABLE audit_log DISABLE TRIGGER audit_log_append_only")
    op.execute("UPDATE audit_log SET recorded_at = occurred_at")
    if postgres:
        op.execute("ALTER TABLE audit_log ENABLE TRIGGER audit_log_append_only")
    with op.batch_alter_table("audit_log") as batch:
        batch.alter_column("recorded_at", existing_type=sa.DateTime(), nullable=False)


def downgrade() -> None:
    with op.batch_alter_table("audit_log") as batch:
        batch.drop_column("recorded_at")
