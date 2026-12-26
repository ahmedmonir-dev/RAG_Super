"""The query_metrics tool: a typed request in, checked SQL and exact numbers out.

The model never writes SQL here. It fills in a MetricRequest from the names in metrics.yaml, and
differences, growth and shares are computed by the database too.
"""

import difflib
from datetime import date
from functools import cache
from pathlib import Path
from typing import Any, Literal, Self

import duckdb
import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from superstore_agent.cache import Cache, key
from superstore_agent.errors import ToolError

Unit = Literal["usd", "percent", "count", "days", "ratio", "points", "text", "unknown"]
Scalar = str | int | float
Operator = Literal["=", "!=", "in", "not in", ">", ">=", "<", "<="]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Metric(_Strict):
    sql: str
    unit: Unit
    description: str


class FieldDef(_Strict):
    sql: str
    type: Literal["name", "number", "date"]
    description: str


class Catalog(_Strict):
    metrics: dict[str, Metric]
    dimensions: dict[str, FieldDef]
    filters_only: dict[str, FieldDef]

    @property
    def filterable(self) -> dict[str, FieldDef]:
        return self.dimensions | self.filters_only


@cache
def catalog() -> Catalog:
    text = (Path(__file__).parent / "metrics.yaml").read_text(encoding="utf-8")
    return Catalog.model_validate(yaml.safe_load(text))


class Filter(_Strict):
    field: str
    op: Operator = "="
    value: Scalar | list[Scalar]


class Comparison(_Strict):
    """Two values of one dimension side by side, such as region West against East."""

    dimension: str
    first: Scalar
    second: Scalar


class MetricRequest(_Strict):
    metrics: list[str] = Field(min_length=1, max_length=5)
    dimensions: list[str] = Field(default=[], max_length=3)
    time_grain: Literal["year", "quarter", "month"] | None = Field(
        default=None, description="One row per calendar period, such as 2016-03, in date order."
    )
    filters: list[Filter] = Field(default=[], max_length=10)
    order_by: str | None = Field(default=None, description="A requested metric or dimension.")
    descending: bool = True
    limit: int = Field(default=50, ge=1, le=200)
    growth: bool = Field(
        default=False, description="Adds change and growth against the period before."
    )
    share: bool = Field(default=False, description="Adds each row's share of the total.")
    compare: Comparison | None = Field(
        default=None, description="Adds difference, growth and ratio of first against second."
    )

    @model_validator(mode="after")
    def _combinations(self) -> Self:
        if self.growth and self.time_grain is None:
            raise ValueError("growth needs a time_grain of year, quarter or month")
        if len(set(self.dimensions)) < len(self.dimensions):
            raise ValueError("a dimension is listed twice")
        if self.time_grain in self.dimensions:
            raise ValueError(
                f"{self.time_grain} is given twice. As a dimension it adds up the same "
                f"{self.time_grain} of all years. As time_grain it gives each {self.time_grain} of "
                "each year. Keep the one you need"
            )
        if self.share and not self.dimensions:
            raise ValueError("share needs at least one dimension to split the total by")
        if self.compare and (self.dimensions or self.time_grain or self.growth or self.share):
            raise ValueError("compare returns one row, so leave out dimensions, time and share")
        # "region != East" with West against East would leave one side empty.
        if self.compare and any(
            f.field == self.compare.dimension and f.op != "in" for f in self.filters
        ):
            raise ValueError(
                f"compare already picks the {self.compare.dimension}, so drop the filter"
            )
        return self


class Column(_Strict):
    name: str
    unit: Unit


class QueryResult(_Strict):
    columns: list[Column]
    rows: list[list[Any]]
    sql: str
    parameters: list[Any] = []
    # More rows existed than were returned.
    truncated: bool = False


FROM = """from sales
join product using (product_key)
join customer using (customer_id)
join location using (location_key)
join date on date.date = sales.order_date"""

# What each grain's period already pins down. Filters on these are applied after growth is
# computed, or "growth in 2016" would lose the 2015 rows it is measured against.
PINNED = {"year": ("year",), "quarter": ("year", "quarter"), "month": ("year", "quarter", "month")}
PERIOD_FORMAT = {
    "year": "year(b.period)::varchar",
    "quarter": "year(b.period) || '-Q' || quarter(b.period)",
    "month": "strftime(b.period, '%Y-%m')",
}


def _suggest(kind: str, name: object, known: list[str]) -> ToolError:
    lower = {k.lower(): k for k in known}
    close = [lower[m] for m in difflib.get_close_matches(str(name).lower(), lower, n=3, cutoff=0.6)]
    if close:
        hint = f"Did you mean {' or '.join(close)}?"
    elif len(known) <= 25:
        hint = f"Available: {', '.join(known)}."
    else:
        hint = f"There are {len(known)} known values and none is close to it."
    return ToolError(f"Unknown {kind} {str(name)!r}. {hint}")


class MetricsEngine:
    def __init__(self, db: duckdb.DuckDBPyConnection) -> None:
        self._db = db
        self._catalog = catalog()
        self._values: dict[str, dict[str, str]] = {}
        years = db.execute("select min(year), max(year) from date").fetchone()
        assert years is not None
        self._years: tuple[int, int] = years
        # The data can't change behind a read-only connection, so the request alone is the key.
        self.cache: Cache[QueryResult] = Cache()

    def query(self, request: MetricRequest) -> QueryResult:
        name = key(request.model_dump())
        found = self.cache.get(name)
        if found is None:
            found = self._run(request)
            self.cache.put(name, found)
        return found

    def _run(self, request: MetricRequest) -> QueryResult:
        if request.compare:
            sql, parameters, columns = self._compare_sql(request, request.compare)
        else:
            sql, parameters, columns = self._grouped_sql(request)
        try:
            # One row more than asked for shows whether the list was cut off.
            rows = self._db.execute(sql, parameters).fetchall()
        except duckdb.InterruptException as error:
            raise ToolError("The query took too long. Ask for less at once.") from error
        shown = [list(row) for row in rows[: request.limit]]
        labels = len(request.dimensions) + (request.time_grain is not None)
        if all(value is None for row in shown for value in row[labels:]):
            raise ToolError("No sales match these filters, so there is nothing to report.")
        return QueryResult(
            columns=columns,
            rows=shown,
            sql=sql,
            parameters=parameters,
            truncated=len(rows) > request.limit,
        )

    # Checking names and values

    def _metric(self, name: str) -> Metric:
        if name not in self._catalog.metrics:
            raise _suggest("metric", name, list(self._catalog.metrics))
        return self._catalog.metrics[name]

    def _dimension(self, name: str) -> FieldDef:
        if name not in self._catalog.dimensions:
            raise _suggest("dimension", name, list(self._catalog.dimensions))
        return self._catalog.dimensions[name]

    def _known(self, name: str, field: FieldDef) -> dict[str, str]:
        if name not in self._values:
            rows = self._db.execute(f"select distinct {field.sql} {FROM} order by 1").fetchall()
            self._values[name] = {str(row[0]).lower(): str(row[0]) for row in rows}
        return self._values[name]

    def _check_value(self, name: str, field: FieldDef, value: Scalar) -> Scalar | date:
        """The value as stored in the data, or an error that names close matches."""
        if field.type == "name":
            known = self._known(name, field)
            if str(value).lower() not in known:
                for other, belongs in self._catalog.dimensions.items():
                    if belongs.type == "name" and str(value).lower() in self._known(other, belongs):
                        longer = [v for k, v in known.items() if k.startswith(str(value).lower())]
                        hint = f" For the {name}, write {longer[0]}." if len(longer) == 1 else ""
                        raise ToolError(
                            f"{value} is a {other}, not a {name}. Use {other} instead.{hint}"
                        )
                raise _suggest(name, value, list(known.values()))
            return known[str(value).lower()]
        if field.type == "date":
            try:
                return date.fromisoformat(str(value))
            except ValueError as error:
                raise ToolError(f"{name} must look like 2016-03-31, not {value!r}.") from error
        try:
            number = float(value)
        except ValueError as error:
            raise ToolError(f"{name} must be a number, not {value!r}.") from error
        first, last = {"year": self._years, "quarter": (1, 4), "month": (1, 12)}.get(
            name, (float("-inf"), float("inf"))
        )
        if name == "discount" and not 0 <= number <= 1:
            raise ToolError(f"discount is a fraction, so write 20% as 0.2, not {value}.")
        if not first <= number <= last:
            raise ToolError(f"The data covers {name} {first} to {last}, so {value} is not in it.")
        return int(number) if number.is_integer() else number

    def _condition(self, item: Filter, column: str | None = None) -> tuple[str, list[Any]]:
        """One filter as SQL with placeholders. Values never become part of the SQL text."""
        fields = self._catalog.filterable
        if item.field in self._catalog.metrics:
            raise ToolError(f"compare can't filter on {item.field}. Use dimensions instead.")
        if item.field not in fields:
            raise _suggest("filter field", item.field, [*fields, *self._catalog.metrics])
        field = fields[item.field]
        column = column or field.sql
        if field.type == "name" and item.op in (">", ">=", "<", "<="):
            raise ToolError(f"{item.field} is a name, so {item.op} makes no sense on it.")
        many = isinstance(item.value, list)
        values = item.value if isinstance(item.value, list) else [item.value]
        if not values:
            raise ToolError(f"The filter on {item.field} has no values.")
        checked = [self._check_value(item.field, field, value) for value in values]
        if item.op in ("in", "not in") or (many and item.op in ("=", "!=")):
            word = "in" if item.op in ("in", "=") else "not in"
            return f"{column} {word} ({', '.join('?' * len(checked))})", checked
        if many:
            raise ToolError(f"{item.op} takes one value, not a list.")
        return f"{column} {item.op} ?", checked

    @staticmethod
    def _total_condition(item: Filter, metric: Metric) -> tuple[str, list[Any]]:
        if isinstance(item.value, list) or item.op in ("in", "not in"):
            raise ToolError(f"A filter on {item.field} takes one number, such as > 10.")
        try:
            number = float(item.value)
        except ValueError as error:
            raise ToolError(f"{item.field} must be a number, not {item.value!r}.") from error
        if metric.unit == "percent" and abs(number) > 1:
            raise ToolError(f"{item.field} is a fraction, so write 20% as 0.2, not {item.value}.")
        return f"b.{item.field} {item.op} ?", [number]

    def _where(self, filters: list[Filter]) -> tuple[str, list[Any]]:
        parts = [self._condition(item) for item in filters]
        if not parts:
            return "", []
        text = "where " + " and ".join(sql for sql, _ in parts)
        return text, [value for _, values in parts for value in values]

    # Building SQL. Every identifier below comes from metrics.yaml, never from the request.

    def _grouped_sql(self, request: MetricRequest) -> tuple[str, list[Any], list[Column]]:
        # A filter on a metric, such as orders > 10, keeps the groups whose total passes. The metric
        # is shown too, so the answer can say by how much.
        on_totals = [f for f in request.filters if f.field in self._catalog.metrics]
        wanted = dict.fromkeys([*request.metrics, *(f.field for f in on_totals)])
        metrics = {name: self._metric(name) for name in wanted}
        dimensions = {name: self._dimension(name) for name in dict.fromkeys(request.dimensions)}
        grain = request.time_grain
        if on_totals and not (dimensions or grain):
            raise ToolError(f"A filter on {on_totals[0].field} needs a dimension to filter by it.")
        pinned = PINNED[grain] if grain and request.growth else ()
        after = [f for f in request.filters if f.field in pinned]
        before = [f for f in request.filters if f not in after and f not in on_totals]

        keys = [f"{field.sql} as {name}" for name, field in dimensions.items()]
        names = list(dimensions)
        if grain:
            keys.insert(0, f"date_trunc('{grain}', sales.order_date)::date as period")
            names.insert(0, "period")
        measures = [f"{metric.sql} as {name}" for name, metric in metrics.items()]
        where, parameters = self._where(before)
        group = f"group by {', '.join(map(str, range(1, len(names) + 1)))}" if names else ""
        ctes = [f"base as (\nselect {', '.join(keys + measures)}\n{FROM}\n{where}\n{group}\n)"]

        select = [f"{PERIOD_FORMAT[grain]} as {grain}"] if grain else []
        select += [f"b.{name}" for name in dimensions]
        columns = [Column(name=grain, unit="text")] if grain else []
        columns += [Column(name=name, unit="text") for name in dimensions]
        joins = ""
        for name, metric in metrics.items():
            select.append(f"b.{name}")
            columns.append(Column(name=name, unit=metric.unit))
        if request.growth:
            # Joined on the period before, not lag(), which would skip over a period without sales.
            same = "".join(f" and p.{name} = b.{name}" for name in dimensions)
            joins += f"\nleft join base p on p.period = b.period - interval '1 {grain}'{same}"
            for name, metric in metrics.items():
                self._add_change(select, columns, name, metric, f"b.{name}", f"p.{name}")
        if request.share:
            # The total ignores filters on the split itself: with region = West, the West's share
            # is measured against all regions, not against the West alone.
            total_filters = [f for f in before if f.field not in dimensions]
            total_where, total_parameters = self._where(total_filters)
            period = f"date_trunc('{grain}', sales.order_date)::date as period, " if grain else ""
            totals = [f"{metric.sql} as {name}" for name, metric in metrics.items()]
            ctes.append(
                f"total as (\nselect {period}{', '.join(totals)}\n{FROM}\n{total_where}"
                f"\n{'group by 1' if grain else ''}\n)"
            )
            parameters += total_parameters
            joins += "\njoin total t on " + ("t.period = b.period" if grain else "true")
            for name, metric in metrics.items():
                if metric.unit not in ("usd", "count") or name == "average_order_value":
                    raise ToolError(f"A share of {name} has no meaning. Use it with a total.")
                select.append(f"b.{name} / nullif(t.{name}, 0) as {name}_share")
                columns.append(Column(name=f"{name}_share", unit="percent"))

        conditions = []
        for item in after:
            sql, values = self._condition(item, f"{item.field}(b.period)")
            conditions.append(sql)
            parameters += values
        for item in on_totals:
            sql, values = self._total_condition(item, metrics[item.field])
            conditions.append(sql)
            parameters += values
        outer = f"\nwhere {' and '.join(conditions)}" if conditions else ""
        order = self._order(request, metrics, dimensions)
        limit = f"\nlimit {request.limit + 1}"
        body = f"\nselect {', '.join(select)}\nfrom base b{joins}{outer}{order}{limit}"
        sql = "with " + ",\n".join(ctes) + body
        return sql, parameters, columns

    def _order(
        self, request: MetricRequest, metrics: dict[str, Metric], dimensions: dict[str, FieldDef]
    ) -> str:
        labels = [f"b.{name}" for name in dimensions]
        if request.time_grain:
            labels.insert(0, "b.period")
        by = request.order_by
        if by is None or by == request.time_grain:
            if request.time_grain:
                direction = " desc" if by and request.descending else ""
                return f"\norder by b.period{direction}, {', '.join([*labels[1:], '1'])}"
            by = by or next(iter(metrics))
        derived = [f"{m}{suffix}" for m in metrics for suffix in ("_change", "_growth", "_share")]
        allowed = [*metrics, *dimensions]
        if request.growth or request.share:
            allowed += derived
        if by not in allowed:
            raise _suggest("order_by", by, [*metrics, *dimensions])
        column = by if by in derived else f"b.{by}"
        # The labels break ties, so the same request always gives the same order.
        direction = "desc" if request.descending else "asc"
        return f"\norder by {', '.join([f'{column} {direction} nulls last', *labels])}"

    def _compare_sql(
        self, request: MetricRequest, compare: Comparison
    ) -> tuple[str, list[Any], list[Column]]:
        field = self._dimension(compare.dimension)
        metrics = {name: self._metric(name) for name in dict.fromkeys(request.metrics)}
        sides, parameters, labels = [], [], []
        pair = [
            self._check_value(compare.dimension, field, value)
            for value in (compare.first, compare.second)
        ]
        if field.type == "number":  # year, quarter, month: change always runs from earlier to later
            pair.sort(key=lambda value: float(str(value)), reverse=True)
        for alias, value in zip(("a", "b"), pair, strict=True):
            labels.append(str(value))
            side = Filter(field=compare.dimension, value=str(value))
            where, values = self._where([*request.filters, side])
            measures = ", ".join(f"{metric.sql} as {name}" for name, metric in metrics.items())
            sides.append(f"{alias} as (\nselect {measures}\n{FROM}\n{where}\n)")
            parameters += values
        select: list[str] = []
        columns: list[Column] = []
        for name, metric in metrics.items():
            for alias, label in zip(("a", "b"), labels, strict=True):
                # Column names carry the user's labels, so quotes in them are doubled.
                title = f"{name} {label}"
                quoted = title.replace('"', '""')
                select.append(f'{alias}.{name} as "{quoted}"')
                columns.append(Column(name=title, unit=metric.unit))
            self._add_change(select, columns, name, metric, f"a.{name}", f"b.{name}")
            select.append(f"a.{name} / nullif(b.{name}, 0) as {name}_ratio")
            columns.append(Column(name=f"{name}_ratio", unit="ratio"))
        sql = "with " + ",\n".join(sides) + "\nselect " + ", ".join(select) + "\nfrom a, b"
        return sql, parameters, columns

    @staticmethod
    def _add_change(
        select: list[str], columns: list[Column], name: str, metric: Metric, new: str, old: str
    ) -> None:
        percent = metric.unit == "percent"
        select.append(f"{new} - {old} as {name}_change")
        columns.append(Column(name=f"{name}_change", unit="points" if percent else metric.unit))
        if not percent:
            # Growth from zero or from a loss is not a meaningful percentage, so it stays empty.
            select.append(f"case when {old} > 0 then {new} / {old} - 1 end as {name}_growth")
            columns.append(Column(name=f"{name}_growth", unit="percent"))
