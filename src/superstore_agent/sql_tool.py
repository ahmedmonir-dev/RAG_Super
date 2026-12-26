"""The run_sql tool: one read-only SELECT over the star schema, for what query_metrics cannot do.

Two independent layers. The parser rejects anything that isn't on the allow-lists below, and the
connection (see warehouse.connect) can't write, reach files or change settings even if the parser
is fooled. sqlglot is a transpiler, not a validator, so it is never the only check.
"""

import duckdb
import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

from superstore_agent.errors import ToolError
from superstore_agent.metrics import Column, QueryResult
from superstore_agent.warehouse import TABLES

MAX_ROWS = 200
MAX_LENGTH = 5_000

# Names as sqlglot reports them. A function that isn't listed is refused, so a new DuckDB function
# that reads files or settings is refused by default.
FUNCTIONS = frozenset(
    """
    ABS AND ANY_VALUE ARG_MAX ARG_MIN AVG CASE CAST CEIL COALESCE CONCAT CORR COUNT COUNT_IF
    CUME_DIST DATE DATE_DIFF DATE_TRUNC DAY DAYNAME DAYOFWEEK DAY_OF_WEEK DENSE_RANK EXISTS EXTRACT
    FIRST_VALUE FLOOR GREATEST IF LAG LAST_VALUE LEAD LEAST LENGTH LN LOG LOWER MAX MEDIAN MIN MOD
    MONTH MONTHNAME NTILE NULLIF OR PERCENTILE_CONT PERCENTILE_DISC PERCENT_RANK POW POWER QUANTILE
    QUARTER RANK ROUND ROW_NUMBER SIGN SQRT STDDEV STDDEV_POP STDDEV_SAMP STRFTIME SUBSTRING SUM
    TIMESTAMP_TRUNC TIME_TO_STR TRIM TRY_CAST UPPER VARIANCE YEAR
    """.split()
)

REFUSED = (exp.Into, exp.Command, exp.DDL, exp.DML, exp.Placeholder, exp.Parameter)


def _check_tables(node: exp.Expression, allowed: set[str]) -> None:
    for table in node.find_all(exp.Table):
        # A table function such as read_csv(...) has no plain identifier as its name.
        plain = isinstance(table.this, exp.Identifier) and not table.db and not table.catalog
        if not plain or table.name.lower() not in allowed:
            name = table.sql(dialect="duckdb")
            raise ToolError(f"Table {name} is not available. Use: {', '.join(TABLES)}.")


def check(sql: str) -> str:
    """The query rebuilt from its parsed form, so what runs is exactly what was checked."""
    if len(sql) > MAX_LENGTH:
        raise ToolError(f"The query is longer than {MAX_LENGTH} characters.")
    try:
        statements = [s for s in sqlglot.parse(sql, dialect="duckdb") if s is not None]
    except (SqlglotError, RecursionError) as error:
        raise ToolError(f"This is not valid SQL: {str(error).splitlines()[0]}") from error
    if len(statements) != 1 or not isinstance(statements[0], exp.Select | exp.SetOperation):
        raise ToolError("Only a single SELECT statement is allowed.")
    query = statements[0]

    if any(True for _ in query.find_all(*REFUSED)):
        raise ToolError("Only a plain SELECT is allowed: no INTO, no parameters, no changes.")
    for function in query.find_all(exp.Func):
        name = function.name if isinstance(function, exp.Anonymous) else function.sql_name()
        if name.upper() not in FUNCTIONS:
            raise ToolError(f"The function {name.lower()} is not allowed.")

    # A CTE may use the real tables and the CTEs before it. A WITH deeper down is refused, because
    # its names would only be valid in part of the query.
    allowed = set(TABLES)
    clause = query.args.get("with_") or query.args.get("with")
    if any(found is not clause for found in query.find_all(exp.With)):
        raise ToolError("Put all WITH clauses at the start of the query.")
    if clause is not None:
        if clause.args.get("recursive"):
            raise ToolError("Recursive queries are not allowed.")
        for cte in clause.expressions:
            _check_tables(cte.this, allowed)
            allowed.add(cte.alias.lower())
    _check_tables(query, allowed)
    return query.sql(dialect="duckdb")


def run_sql(db: duckdb.DuckDBPyConnection, sql: str) -> QueryResult:
    checked = check(sql)
    try:
        cursor = db.execute(checked)
        names = [column[0] for column in cursor.description or []]
        rows = cursor.fetchmany(MAX_ROWS + 1)
    except duckdb.InterruptException as error:
        raise ToolError("The query took too long. Make it simpler.") from error
    except duckdb.Error as error:
        # DuckDB's own message names the wrong column, which lets the model correct itself.
        raise ToolError(f"The query failed: {str(error).splitlines()[0]}") from error
    return QueryResult(
        # The unit of a free query is unknown, so the answer writer must not add one.
        columns=[Column(name=name, unit="unknown") for name in names],
        rows=[list(row) for row in rows[:MAX_ROWS]],
        sql=checked,
        truncated=len(rows) > MAX_ROWS,
    )
