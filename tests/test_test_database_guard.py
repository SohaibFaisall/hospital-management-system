"""The suite empties and downgrades its PostgreSQL database, so it must be the test one."""

import pytest

from tests.conftest import require_test_database

SERVER = "postgresql+psycopg://hms:s3cret@127.0.0.1:5433"


@pytest.mark.parametrize(
    "database",
    ["hms", "hms_mono", "hms_patients", "hms_test_old", "", "hms_test?dbname=hms"],
)
def test_any_other_postgresql_database_is_refused(database):
    with pytest.raises(pytest.UsageError) as refused:
        require_test_database(f"{SERVER}/{database}")

    assert "hms_test" in str(refused.value)
    assert "s3cret" not in str(refused.value)


@pytest.mark.parametrize("url", [None, "", f"{SERVER}/hms_test", "sqlite:///scratch.db"])
def test_the_test_database_or_no_postgresql_at_all_is_accepted(url):
    assert require_test_database(url) == url
