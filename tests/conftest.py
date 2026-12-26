import pytest

from superstore_agent.metrics import MetricsEngine
from superstore_agent.warehouse import connect


@pytest.fixture(scope="session")
def db(tmp_path_factory):
    with connect(tmp_path_factory.mktemp("db") / "superstore.duckdb") as connection:
        yield connection


@pytest.fixture(scope="session")
def engine(db):
    return MetricsEngine(db)
