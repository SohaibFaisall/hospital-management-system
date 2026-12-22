"""The outbox row is written in the same transaction as the change it announces."""

import pytest
from sqlalchemy import func, select

import hms.db_models  # noqa: F401  (registers the outbox table)
from hms.modules.patients.events import PatientRegistered
from hms.shared import event_codec
from hms.shared.db import Database
from hms.shared.events import DomainEvent, EventBus
from hms.shared.outbox import OutboxMessage, OutboxWriter


def count_rows(database: Database) -> int:
    with database.session_factory() as session:
        return session.scalar(select(func.count()).select_from(OutboxMessage)) or 0


def test_outbox_row_commits_with_the_change(database):
    bus = EventBus()
    bus.subscribe_all(OutboxWriter("patients"))
    event = PatientRegistered(patient_id="p1", mrn="MRN-1", actor="dr.test")

    with database.session_factory.begin() as session:
        bus.publish(event, session)

    with database.session_factory() as session:
        row = session.scalars(select(OutboxMessage)).one()
    assert row.event_id == event.event_id
    assert row.routing_key == "patients.PatientRegistered"
    assert event_codec.decode(row.body) == event
    assert row.sent_at is None


def test_outbox_row_rolls_back_with_the_change(database):
    bus = EventBus()
    bus.subscribe_all(OutboxWriter("patients"))

    def fail(event: DomainEvent, session) -> None:
        raise RuntimeError("a later handler failed")

    bus.subscribe(PatientRegistered, fail)

    with pytest.raises(RuntimeError), database.session_factory.begin() as session:
        bus.publish(PatientRegistered(patient_id="p1", mrn="MRN-1"), session)

    assert count_rows(database) == 0


@pytest.mark.parametrize("table", ["outbox", "audit_log"])
def test_table_matches_the_migration(postgres_url, table):
    """alembic check, restricted to one table: the model and the migration agree."""
    if not postgres_url:
        pytest.skip("migrations run on PostgreSQL only")
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    from hms.shared.db import Base

    db = Database(postgres_url)
    try:
        with db.engine.connect() as connection:
            context = MigrationContext.configure(
                connection,
                opts={
                    "compare_type": True,
                    "include_object": lambda obj, name, type_, reflected, compare_to: (
                        name == table if type_ == "table" else True
                    ),
                },
            )
            diff = compare_metadata(context, Base.metadata)
    finally:
        db.engine.dispose()
    assert diff == []
