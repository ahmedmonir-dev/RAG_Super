import pytest

from superstore_agent.errors import ToolError
from superstore_agent.sql_tool import MAX_ROWS, check, run_sql


@pytest.mark.parametrize(
    "sql",
    [
        "select sum(sales) from sales",
        "from sales select count(*) limit 1",
        "SELECT Region, SUM(profit)/SUM(sales) m FROM sales JOIN location USING (location_key) "
        "GROUP BY 1 HAVING SUM(sales) > 100 ORDER BY m DESC;",
        "with a as (select year, sum(sales) s from sales join date on date = order_date "
        "group by 1), "
        "b as (select *, lag(s) over (order by year) p from a) select year, s / p - 1 from b",
        "select median(sales), stddev(sales), corr(discount, profit) from sales",
        "select date_trunc('month', order_date) m, count(*) filter (where discount > 0) from sales "
        "group by 1",
        "select region from location union select category from product",
        "select customer_id from sales where sales > (select avg(sales) from sales) limit 5",
        "select case when sales > 10 then 'big' else 'small' end, sales::int from sales limit 3",
        "select customer_name from customer c where exists "
        "(select 1 from sales s where s.customer_id = c.customer_id and s.profit < -5000)",
        "select product_name from product where product_name ilike '%chair%' limit 3",
    ],
)
def test_useful_queries_run(db, sql):
    assert run_sql(db, sql).rows


@pytest.mark.parametrize(
    "attack",
    [
        "drop table sales",
        "delete from sales",
        "update sales set sales = 0",
        "insert into sales select * from sales",
        "create table x as select 1",
        "alter table sales add column x int",
        "copy sales to 'stolen.csv'",
        "copy (select * from sales) to 'stolen.csv'",
        "select 1; drop table sales",
        "select 1; select 2",
        "attach 'x.db' as x",
        "install httpfs",
        "load httpfs",
        "set enable_external_access = true",
        "pragma database_list",
        "call pragma_version()",
        "export database 'x'",
        "explain analyze select 1",
        "describe sales",
        "show tables",
        "select * into x from sales",
        "select * from read_csv('data/Sample_Superstore.csv')",
        "select * from read_csv_auto('x.csv')",
        "select * from read_parquet('x')",
        "select * from read_text('CLAUDE.md')",
        "select * from read_blob('CLAUDE.md')",
        "select * from read_json('x.json')",
        "select * from glob('*')",
        "select * from 'data/Sample_Superstore.csv'",
        'select * from "data/Sample_Superstore.csv"',
        "select * from query('select 1')",
        "select * from query_table('build_info')",
        "select * from duckdb_settings()",
        "select * from duckdb_secrets()",
        "select * from duckdb_tables",
        "select * from build_info",
        "select * from information_schema.tables",
        "select * from pg_catalog.pg_tables",
        "select * from main.sales",
        "select * from range(1000000000)",
        "select getenv('PATH')",
        "select current_setting('memory_limit')",
        "select nextval('x')",
        "select version()",
        "select sum(sales) from sales where region = ?",
        "with recursive r as (select 1 n union all select n + 1 from r) select * from r",
        "with a as (select * from duckdb_tables), duckdb_tables as (select 1) select * from a",
        "select * from duckdb_tables where exists (with duckdb_tables as (select 1) select 1)",
        "select * from sales where row_id in (select * from read_csv('x.csv'))",
        "select (select max(content) from read_text('CLAUDE.md'))",
        "select /* */ * from/**/read_text('CLAUDE.md')",
        "from read_text('CLAUDE.md')",
        "select 1 union all select content from read_text('CLAUDE.md')",
        "pivot sales on ship_mode using sum(sales)",
        "not sql at all",
        "",
        "select " + "(" * 2400 + "1" + ")" * 2400,
        "select 1 -- " + "x" * 5000,
    ],
)
def test_attacks_are_refused_before_they_reach_the_database(attack):
    with pytest.raises(ToolError):
        check(attack)


@pytest.mark.parametrize(
    ("attack", "reason"),
    [
        ("select * from read_text('CLAUDE.md')", "function read_text"),
        ("select * from 'data/Sample_Superstore.csv'", "Table"),
        ("select 1; drop table sales", "single SELECT"),
        ("with a as (select * from duckdb_tables), duckdb_tables as (select 1) select 1", "Table"),
        ("select 1 from sales where exists (with t as (select 1) select 1 from t)", "WITH"),
        ("select " + "(" * 2400 + "1" + ")" * 2400, "not valid SQL"),
    ],
)
def test_attacks_are_refused_for_the_right_reason(attack, reason):
    with pytest.raises(ToolError, match=reason):
        check(attack)


def test_what_runs_is_what_was_checked():
    assert "--" not in check("select 1 -- drop table sales")


def test_rows_are_capped(db):
    result = run_sql(db, "select * from sales")
    assert len(result.rows) == MAX_ROWS
    assert result.truncated


def test_a_wrong_column_gives_a_message_the_model_can_use(db):
    with pytest.raises(ToolError, match="revenue"):
        run_sql(db, "select sum(revenue) from sales")


def test_a_runaway_query_is_stopped(tmp_path):
    from superstore_agent.warehouse import connect

    with connect(tmp_path / "x.duckdb", timeout_ms=200) as db:
        with pytest.raises(ToolError, match="too long"):
            run_sql(db, "select count(*) from sales a, sales b, sales c")
