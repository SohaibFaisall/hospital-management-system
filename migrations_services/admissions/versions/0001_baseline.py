"""admissions baseline: wards, beds, admissions, bed assignments and the outbox.

The DDL is copied from the monolith's revisions 81cba898b97b, ac9106156dcc and c3d8f1a47b52.

Revision ID: 0001
Revises:
Create Date: 2026-12-22 12:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NEW_STATUS = "status IN ('admitted', 'discharged', 'cancelled')"
NEW_CONSISTENCY = (
    "(status = 'admitted' AND discharged_at IS NULL AND disposition IS NULL"
    " AND cancelled_at IS NULL)"
    " OR (status = 'discharged' AND discharged_at IS NOT NULL AND disposition IS NOT NULL"
    " AND cancelled_at IS NULL)"
    " OR (status = 'cancelled' AND cancelled_at IS NOT NULL"
    " AND cancellation_reason IS NOT NULL"
    " AND discharged_at IS NULL AND disposition IS NULL)"
)


def _replace_admission_checks(status: str, consistency: str) -> None:
    with op.batch_alter_table("admissions") as batch:
        batch.drop_constraint("ck_admissions_status", type_="check")
        batch.drop_constraint("ck_admissions_discharge_consistency", type_="check")
        batch.create_check_constraint("ck_admissions_status", status)
        batch.create_check_constraint("ck_admissions_discharge_consistency", consistency)


def upgrade() -> None:
    op.create_table(
        "wards",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("code", sa.String(length=20), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("ward_type", sa.String(length=20), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint(
            "ward_type IN ('general', 'icu', 'maternity', 'pediatric', 'surgical')",
            name="ck_wards_type",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("code"),
    )
    op.create_table(
        "beds",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("ward_id", sa.String(length=36), nullable=False),
        sa.Column("label", sa.String(length=20), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint(
            "status IN ('available', 'occupied', 'cleaning', 'out_of_service')",
            name="ck_beds_status",
        ),
        sa.ForeignKeyConstraint(
            ["ward_id"],
            ["wards.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("ward_id", "label", name="uq_beds_ward_label"),
    )
    op.create_index(op.f("ix_beds_ward_id"), "beds", ["ward_id"], unique=False)
    op.create_table(
        "admissions",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("patient_id", sa.String(length=36), nullable=False),
        sa.Column("attending_practitioner_id", sa.String(length=36), nullable=True),
        sa.Column("current_bed_id", sa.String(length=36), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("reason", sa.String(length=500), nullable=False),
        sa.Column("admitted_at", sa.DateTime(), nullable=False),
        sa.Column("discharged_at", sa.DateTime(), nullable=True),
        sa.Column("disposition", sa.String(length=30), nullable=True),
        sa.Column("discharge_summary", sa.String(length=2000), nullable=True),
        sa.CheckConstraint(
            "(status = 'admitted' AND discharged_at IS NULL AND disposition IS NULL) OR (status = 'discharged' AND discharged_at IS NOT NULL AND disposition IS NOT NULL)",
            name="ck_admissions_discharge_consistency",
        ),
        sa.CheckConstraint(
            "disposition IS NULL OR disposition IN ('home', 'transferred_out', 'against_medical_advice', 'deceased')",
            name="ck_admissions_disposition",
        ),
        sa.CheckConstraint("status IN ('admitted', 'discharged')", name="ck_admissions_status"),
        sa.ForeignKeyConstraint(
            ["current_bed_id"],
            ["beds.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_admissions_patient_id"), "admissions", ["patient_id"], unique=False)
    op.create_index(
        "uq_admissions_one_active_per_patient",
        "admissions",
        ["patient_id"],
        unique=True,
        postgresql_where=sa.text("status = 'admitted'"),
        sqlite_where=sa.text("status = 'admitted'"),
    )
    op.create_index(
        "uq_admissions_one_patient_per_bed",
        "admissions",
        ["current_bed_id"],
        unique=True,
        postgresql_where=sa.text("status = 'admitted'"),
        sqlite_where=sa.text("status = 'admitted'"),
    )
    op.create_table(
        "bed_assignments",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("admission_id", sa.String(length=36), nullable=False),
        sa.Column("bed_id", sa.String(length=36), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=False),
        sa.Column("ended_at", sa.DateTime(), nullable=True),
        sa.CheckConstraint(
            "ended_at IS NULL OR ended_at >= started_at", name="ck_bed_assignments_order"
        ),
        sa.ForeignKeyConstraint(
            ["admission_id"],
            ["admissions.id"],
        ),
        sa.ForeignKeyConstraint(
            ["bed_id"],
            ["beds.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_bed_assignments_admission_id"), "bed_assignments", ["admission_id"], unique=False
    )
    op.create_index(op.f("ix_bed_assignments_bed_id"), "bed_assignments", ["bed_id"], unique=False)
    # ac9106156dcc: cancellation, which also changes two of the checks above.
    op.add_column("admissions", sa.Column("cancelled_at", sa.DateTime(), nullable=True))
    op.add_column(
        "admissions", sa.Column("cancellation_reason", sa.String(length=500), nullable=True)
    )
    _replace_admission_checks(NEW_STATUS, NEW_CONSISTENCY)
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
    op.drop_index(op.f("ix_bed_assignments_bed_id"), table_name="bed_assignments")
    op.drop_index(op.f("ix_bed_assignments_admission_id"), table_name="bed_assignments")
    op.drop_table("bed_assignments")
    op.drop_index(
        "uq_admissions_one_patient_per_bed",
        table_name="admissions",
        postgresql_where=sa.text("status = 'admitted'"),
        sqlite_where=sa.text("status = 'admitted'"),
    )
    op.drop_index(
        "uq_admissions_one_active_per_patient",
        table_name="admissions",
        postgresql_where=sa.text("status = 'admitted'"),
        sqlite_where=sa.text("status = 'admitted'"),
    )
    op.drop_index(op.f("ix_admissions_patient_id"), table_name="admissions")
    op.drop_table("admissions")
    op.drop_index(op.f("ix_beds_ward_id"), table_name="beds")
    op.drop_table("beds")
    op.drop_table("wards")
