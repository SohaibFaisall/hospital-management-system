"""patients: emergency contact

Revision ID: e1f0a3c5b7d9
Revises: d4a9e6b15c83
Create Date: 2026-12-23 18:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e1f0a3c5b7d9"
down_revision: str | None = "d4a9e6b15c83"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("patients", sa.Column("emergency_contact_name", sa.String(100), nullable=True))
    op.add_column("patients", sa.Column("emergency_contact_phone", sa.String(20), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("patients") as batch:
        batch.drop_column("emergency_contact_phone")
        batch.drop_column("emergency_contact_name")
