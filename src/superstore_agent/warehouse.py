"""Builds the DuckDB star schema from the CSV and opens it locked down.

sales is the fact table, one row per order line. product, customer, location and date describe it.
"""

import hashlib
import os
import tempfile
from pathlib import Path

import duckdb

from superstore_agent.data import CSV_PATH, load_sales

DB_PATH = CSV_PATH.parents[1] / "var" / "superstore.duckdb"

TABLES = ("sales", "product", "customer", "location", "date")

QUERY_TIMEOUT_MS = 5_000

# A product ID can stand for two products, so ID and name together identify one. A postal code can
# cover two cities, so the same goes for code and city. Both get a surrogate key.
SCHEMA = """
create table product as
select row_number() over (order by product_id, product_name)::integer as product_key, *
from (select distinct product_id, product_name, sub_category, category from lines);

create table customer as
select distinct customer_id, customer_name, segment from lines order by customer_id;

create table location as
select row_number() over (order by postal_code, city)::integer as location_key, *
from (select distinct postal_code, city, state, region from lines);

create table date as
select
    day::date as date,
    year(day)::integer as year,
    quarter(day)::integer as quarter,
    month(day)::integer as month,
    monthname(day) as month_name
from generate_series(
    (select date_trunc('year', min(order_date)) from lines),
    (select date_trunc('year', max(order_date)) + interval '1 year' - interval '1 day' from lines),
    interval '1 day'
) as days(day);

create table sales as
select
    l.row_id, l.order_id, l.order_date::date as order_date, l.ship_date::date as ship_date,
    l.ship_mode, l.customer_id, p.product_key, g.location_key,
    l.sales, l.quantity, l.discount, l.profit
from lines l
join product p using (product_id, product_name)
join location g using (postal_code, city)
order by l.row_id;
"""


def data_version(csv_path: Path = CSV_PATH) -> str:
    """Changes whenever the data or the schema changes. Cached answers will be keyed on it."""
    digest = hashlib.sha256(csv_path.read_bytes())
    digest.update(SCHEMA.encode())
    return digest.hexdigest()[:12]


def _stored_version(db_path: Path) -> str | None:
    if not db_path.exists():
        return None
    try:
        with duckdb.connect(str(db_path), read_only=True) as db:
            row = db.execute("select version from build_info").fetchone()
    except duckdb.Error:  # an unreadable or older file is simply built again
        return None
    return str(row[0]) if row else None


def build(db_path: Path = DB_PATH, csv_path: Path = CSV_PATH) -> Path:
    """Builds the database file unless it is already up to date."""
    version = data_version(csv_path)
    if _stored_version(db_path) == version:
        return db_path
    db_path.parent.mkdir(parents=True, exist_ok=True)
    # Built beside the target and then swapped in, so nobody can open a half-built file.
    with tempfile.TemporaryDirectory(dir=db_path.parent) as folder:
        fresh = Path(folder) / "build.duckdb"
        with duckdb.connect(str(fresh)) as db:
            db.register("lines", load_sales(csv_path))
            db.execute(SCHEMA)
            db.unregister("lines")
            db.execute("create table build_info as select ? as version", [version])
        os.replace(fresh, db_path)
    return db_path


def connect(
    db_path: Path = DB_PATH, timeout_ms: int = QUERY_TIMEOUT_MS
) -> duckdb.DuckDBPyConnection:
    """A read-only connection that cannot reach files or the network.

    DuckDB calls these settings defence in depth, not a sandbox. In production the process must
    also run in a restricted container.
    """
    db = duckdb.connect(str(build(db_path)), read_only=True)
    for setting, value in (
        ("allow_community_extensions", "false"),
        ("autoinstall_known_extensions", "false"),
        ("autoload_known_extensions", "false"),
        ("allow_persistent_secrets", "false"),
        ("python_enable_replacements", "false"),  # SQL must not see Python variables
        ("threads", "4"),
        ("memory_limit", "'512MB'"),
        ("max_temp_directory_size", "'0MB'"),
        ("max_execution_time", str(int(timeout_ms))),
        ("enable_external_access", "false"),
        ("lock_configuration", "true"),  # last: nothing can be changed after this
    ):
        db.execute(f"set {setting} = {value}")
    return db
