"""The star schema loses nothing, and the connection is locked even without the SQL check."""

import duckdb
import pytest

from superstore_agent import warehouse


def one(db, sql):
    return db.execute(sql).fetchone()[0]


def test_no_rows_are_lost_or_doubled_by_the_joins(db, engine):
    result = engine.query(request(metrics=["order_lines", "sales", "profit"]))
    lines, sales, profit = result.rows[0]
    assert lines == 9994
    assert sales == pytest.approx(2297200.86, abs=0.01)
    assert profit == pytest.approx(286397.02, abs=0.01)


def request(**fields):
    from superstore_agent.metrics import MetricRequest

    return MetricRequest(**fields)


@pytest.mark.parametrize(
    ("table", "key"),
    [
        ("product", "product_key"),
        ("customer", "customer_id"),
        ("location", "location_key"),
        ("date", "date"),
        ("sales", "row_id"),
    ],
)
def test_keys_are_unique(db, table, key):
    assert one(db, f"select count(*) - count(distinct {key}) from {table}") == 0


def test_trap_one_product_id_with_two_names(db):
    sql = "select count(*) from (select product_id from product group by 1 having count(*) > 1)"
    assert one(db, sql) == 32


def test_trap_postal_codes(db):
    assert one(db, "select count(*) from location where length(postal_code) <> 5") == 0
    assert one(db, "select city from location where postal_code = '06824'") == "Fairfield"


def test_trap_same_product_twice_in_one_order(db):
    sql = """select count(*) - count(distinct (order_id, product_id))
             from sales join product using (product_key)"""
    assert one(db, sql) == 8


def test_every_day_is_in_the_calendar(db):
    assert one(db, "select count(*) from date") == 365 * 4 + 1


def test_rebuilds_only_when_the_data_changes(tmp_path):
    csv, target = tmp_path / "data.csv", tmp_path / "test.duckdb"
    text = warehouse.CSV_PATH.read_bytes()
    csv.write_bytes(text)
    warehouse.build(target, csv)
    first = target.stat().st_mtime_ns
    warehouse.build(target, csv)
    assert target.stat().st_mtime_ns == first
    csv.write_bytes(b"\r\n".join(text.splitlines()[:101]))
    warehouse.build(target, csv)
    with duckdb.connect(str(target), read_only=True) as db:
        assert one(db, "select count(*) from sales") == 100


@pytest.mark.parametrize(
    "attack",
    [
        "drop table sales",
        "insert into build_info values ('x')",
        "create table x as select 1",
        "copy sales to 'stolen.csv'",
        "select * from read_csv('data/Sample_Superstore.csv')",
        "select * from read_text('CLAUDE.md')",
        "select * from 'data/Sample_Superstore.csv'",
        "select * from glob('*')",
        "attach 'other.duckdb' as other",
        "install httpfs",
        "load httpfs",
        "set enable_external_access = true",
        "set memory_limit = '10GB'",
        "set max_execution_time = 0",
        "reset lock_configuration",
    ],
)
def test_connection_alone_stops_attacks(db, attack):
    """The second layer, tested by skipping the first."""
    with pytest.raises(duckdb.Error):
        db.execute(attack).fetchall()


def test_python_variables_are_invisible_to_sql(db):
    import pandas as pd

    secret = pd.DataFrame({"password": ["x"]})
    with pytest.raises(duckdb.CatalogException):
        db.execute("select * from secret")
    assert len(secret) == 1


def test_slow_queries_are_stopped(tmp_path):
    with warehouse.connect(tmp_path / "test.duckdb", timeout_ms=200) as db:
        with pytest.raises(duckdb.InterruptException):
            db.execute("select count(*) from sales a, sales b, sales c").fetchall()
