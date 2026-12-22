"""billing baseline: the billing tables with the seeded synthetic price list, and the outbox.

The DDL is copied from the monolith's revisions ac9106156dcc and c3d8f1a47b52.

Revision ID: 0001
Revises:
Create Date: 2026-12-22 12:00:00
"""

from collections.abc import Sequence
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Synthetic prices in pence; mirrors billing.service.DEFAULT_TARIFFS at this revision.
DEFAULT_TARIFFS = [
    ("ADMISSION", "Admission fee", 25_000),
    ("BED_DAY_GENERAL", "Bed day, general ward", 40_000),
    ("BED_DAY_ICU", "Bed day, intensive care", 180_000),
    ("BED_DAY_MATERNITY", "Bed day, maternity", 50_000),
    ("BED_DAY_PEDIATRIC", "Bed day, paediatrics", 45_000),
    ("BED_DAY_SURGICAL", "Bed day, surgical ward", 60_000),
]


def upgrade() -> None:
    op.create_table(
        "billing_accounts",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("admission_id", sa.String(length=36), nullable=False),
        sa.Column("patient_id", sa.String(length=36), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("total_minor", sa.Integer(), nullable=False),
        sa.Column("paid_minor", sa.Integer(), nullable=False),
        sa.Column("opened_at", sa.DateTime(), nullable=False),
        sa.Column("invoiced_at", sa.DateTime(), nullable=True),
        sa.Column("voided_at", sa.DateTime(), nullable=True),
        sa.Column("void_reason", sa.String(length=500), nullable=True),
        sa.CheckConstraint(
            "status IN ('open', 'invoiced', 'paid', 'void')", name="ck_billing_accounts_status"
        ),
        sa.CheckConstraint(
            "total_minor >= 0 AND paid_minor >= 0 AND paid_minor <= total_minor",
            name="ck_billing_accounts_amounts",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("admission_id"),
    )
    op.create_index(
        op.f("ix_billing_accounts_patient_id"), "billing_accounts", ["patient_id"], unique=False
    )
    op.create_table(
        "billing_processed_events",
        sa.Column("event_id", sa.String(length=36), nullable=False),
        sa.Column("event_name", sa.String(length=100), nullable=False),
        sa.Column("processed_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("event_id"),
    )
    op.create_table(
        "tariffs",
        sa.Column("code", sa.String(length=40), nullable=False),
        sa.Column("description", sa.String(length=200), nullable=False),
        sa.Column("unit_price_minor", sa.Integer(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("unit_price_minor >= 0", name="ck_tariffs_price"),
        sa.PrimaryKeyConstraint("code"),
    )
    op.create_table(
        "billing_charge_lines",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("account_id", sa.String(length=36), nullable=False),
        sa.Column("code", sa.String(length=40), nullable=False),
        sa.Column("description", sa.String(length=200), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("unit_price_minor", sa.Integer(), nullable=False),
        sa.Column("amount_minor", sa.Integer(), nullable=False),
        sa.Column("service_date", sa.Date(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint(
            "amount_minor = quantity * unit_price_minor", name="ck_charge_lines_arithmetic"
        ),
        sa.CheckConstraint("quantity > 0", name="ck_charge_lines_quantity"),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["billing_accounts.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_billing_charge_lines_account_id"),
        "billing_charge_lines",
        ["account_id"],
        unique=False,
    )
    op.create_table(
        "billing_payments",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("account_id", sa.String(length=36), nullable=False),
        sa.Column("amount_minor", sa.Integer(), nullable=False),
        sa.Column("method", sa.String(length=20), nullable=False),
        sa.Column("reference", sa.String(length=100), nullable=True),
        sa.Column("received_by", sa.String(length=100), nullable=False),
        sa.Column("received_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint(
            "method IN ('cash', 'card', 'bank_transfer', 'insurance')", name="ck_payments_method"
        ),
        sa.CheckConstraint("amount_minor > 0", name="ck_payments_amount"),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["billing_accounts.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_billing_payments_account_id"), "billing_payments", ["account_id"], unique=False
    )
    op.create_table(
        "billing_stay_segments",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("account_id", sa.String(length=36), nullable=False),
        sa.Column("ward_type", sa.String(length=20), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=False),
        sa.Column("ended_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["billing_accounts.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_billing_stay_segments_account_id"),
        "billing_stay_segments",
        ["account_id"],
        unique=False,
    )
    op.create_index(
        "uq_billing_segments_one_open_per_account",
        "billing_stay_segments",
        ["account_id"],
        unique=True,
        postgresql_where=sa.text("ended_at IS NULL"),
        sqlite_where=sa.text("ended_at IS NULL"),
    )
    tariffs = sa.table(
        "tariffs",
        sa.column("code", sa.String),
        sa.column("description", sa.String),
        sa.column("unit_price_minor", sa.Integer),
        sa.column("updated_at", sa.DateTime),
    )
    now = datetime.now(UTC).replace(tzinfo=None)
    op.bulk_insert(
        tariffs,
        [
            {"code": c, "description": d, "unit_price_minor": p, "updated_at": now}
            for c, d, p in DEFAULT_TARIFFS
        ],
    )
    op.create_table(
        "outbox",
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            autoincrement=True,
            nullable=False,
        ),
        sa.Column("event_id", sa.String(length=36), nullable=False),
        sa.Column("routing_key", sa.String(length=150), nullable=False),
        sa.Column("body", sa.LargeBinary(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("event_id"),
    )
    op.create_index(
        "ix_outbox_unsent",
        "outbox",
        ["id"],
        unique=False,
        postgresql_where=sa.text("sent_at IS NULL"),
        sqlite_where=sa.text("sent_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index(
        "ix_outbox_unsent",
        table_name="outbox",
        postgresql_where=sa.text("sent_at IS NULL"),
        sqlite_where=sa.text("sent_at IS NULL"),
    )
    op.drop_table("outbox")
    op.drop_index(
        "uq_billing_segments_one_open_per_account",
        table_name="billing_stay_segments",
        postgresql_where=sa.text("ended_at IS NULL"),
        sqlite_where=sa.text("ended_at IS NULL"),
    )
    op.drop_index(op.f("ix_billing_stay_segments_account_id"), table_name="billing_stay_segments")
    op.drop_table("billing_stay_segments")
    op.drop_index(op.f("ix_billing_payments_account_id"), table_name="billing_payments")
    op.drop_table("billing_payments")
    op.drop_index(op.f("ix_billing_charge_lines_account_id"), table_name="billing_charge_lines")
    op.drop_table("billing_charge_lines")
    op.drop_table("tariffs")
    op.drop_table("billing_processed_events")
    op.drop_index(op.f("ix_billing_accounts_patient_id"), table_name="billing_accounts")
    op.drop_table("billing_accounts")
