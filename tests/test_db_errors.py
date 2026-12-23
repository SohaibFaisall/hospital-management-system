"""Database errors are logged in full by the relay and the consumer, so the statement's
values (patients' names, for example) must not be part of their text."""

import pytest
import sqlalchemy
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from hms.shared.db import Database
from tests.conftest import PROJECT_ROOT
from tests.test_service_migrations import service_config

SECRET = "Synthetic-Surname-4711"


def test_a_database_error_does_not_contain_the_statements_values(postgres_url):
    database = Database(postgres_url or "sqlite://")
    try:
        with pytest.raises(DBAPIError) as failed, database.engine.connect() as connection:
            connection.execute(text("SELECT :name FROM no_such_table"), {"name": SECRET})
    finally:
        database.engine.dispose()

    assert "no_such_table" in str(failed.value)
    assert SECRET not in str(failed.value)


@pytest.mark.parametrize("environment", ["monolith", "service"])
def test_the_migration_environments_hide_values_too(monkeypatch, environment):
    class Stop(Exception):
        pass

    options = {}

    def engine_from_config(*_args, **kwargs):
        options.update(kwargs)
        raise Stop  # before anything connects

    monkeypatch.setattr(sqlalchemy, "engine_from_config", engine_from_config)
    if environment == "monolith":
        config = Config(str(PROJECT_ROOT / "alembic.ini"))
        config.set_main_option("sqlalchemy.url", "postgresql+psycopg://nobody@127.0.0.1:1/nothing")
    else:
        url = "postgresql+psycopg://nobody@127.0.0.1:1/hms_test_billing"
        config = service_config("billing", url)

    with pytest.raises(Stop):
        command.upgrade(config, "head")

    assert options["hide_parameters"] is True
