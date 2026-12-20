"""database safeguards: check constraints and append-only audit log

Revision ID: b7c41e2d9f30
Revises: a50a1aa50f13
Create Date: 2026-12-20 06:30:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "b7c41e2d9f30"
down_revision: str | None = "a50a1aa50f13"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_check_constraint(
        "ck_patients_gender", "patients", "gender IN ('male', 'female', 'other', 'unknown')"
    )
    op.create_check_constraint("ck_appointments_time_order", "appointments", "end_at > start_at")
    op.create_check_constraint(
        "ck_appointments_status", "appointments", "status IN ('booked', 'cancelled', 'completed')"
    )

    if op.get_bind().dialect.name == "postgresql":
        # Defence in depth: the database itself refuses to change audit history.
        # The hash chain still detects tampering by anyone able to disable this trigger.
        op.execute(
            """
            CREATE FUNCTION audit_log_reject_change() RETURNS trigger AS $$
            BEGIN
                RAISE EXCEPTION 'audit_log is append-only: % is not allowed', TG_OP
                    USING ERRCODE = 'insufficient_privilege';
            END;
            $$ LANGUAGE plpgsql;
            """
        )
        op.execute(
            """
            CREATE TRIGGER audit_log_append_only
            BEFORE UPDATE OR DELETE ON audit_log
            FOR EACH ROW EXECUTE FUNCTION audit_log_reject_change();
            """
        )


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP TRIGGER IF EXISTS audit_log_append_only ON audit_log")
        op.execute("DROP FUNCTION IF EXISTS audit_log_reject_change()")
    op.drop_constraint("ck_appointments_status", "appointments", type_="check")
    op.drop_constraint("ck_appointments_time_order", "appointments", type_="check")
    op.drop_constraint("ck_patients_gender", "patients", type_="check")
