"""billing: emergency fee

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-23 19:00:00
"""

from collections.abc import Sequence
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TARIFFS = sa.table(
    "tariffs",
    sa.column("code", sa.String),
    sa.column("description", sa.String),
    sa.column("unit_price_minor", sa.Integer),
    sa.column("updated_at", sa.DateTime),
)


def upgrade() -> None:
    op.bulk_insert(
        TARIFFS,
        [
            {
                "code": "EMERGENCY",
                "description": "Emergency admission fee",
                "unit_price_minor": 15_000,
                "updated_at": datetime.now(UTC).replace(tzinfo=None),
            }
        ],
    )


def downgrade() -> None:
    op.execute(TARIFFS.delete().where(TARIFFS.c.code == "EMERGENCY"))
