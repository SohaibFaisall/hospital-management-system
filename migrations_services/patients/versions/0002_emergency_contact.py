"""patients: emergency contact

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-23 18:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("patients", sa.Column("emergency_contact_name", sa.String(100), nullable=True))
    op.add_column("patients", sa.Column("emergency_contact_phone", sa.String(20), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("patients") as batch:
        batch.drop_column("emergency_contact_phone")
        batch.drop_column("emergency_contact_name")
