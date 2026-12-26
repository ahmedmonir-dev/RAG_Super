"""Repairs the format of tool arguments, never their meaning.

Small models often send the right request in the wrong wrapping: a list as the string "['sales']",
"==" for "=", or empty values for options they don't need. Only such unambiguous cases are repaired
here. Names and values are left alone, and MetricRequest still checks the result.
"""

import ast
import json
from typing import Any

GRAINS = ("year", "quarter", "month")
LISTS = ("metrics", "dimensions", "filters")
OPERATORS = {"==": "=", "<>": "!=", "eq": "=", "equals": "="}


def _unwrap(value: Any) -> Any:
    """A list or object that was sent as text. literal_eval reads values only and runs no code."""
    if not isinstance(value, str) or value.strip()[:1] not in ("[", "{"):
        return value
    # Small models also forget the last bracket, as in '[{"field": "year"}'.
    for text in (value, f"{value}]", f"{value}}}", f"{value}}}]"):
        for parse in (json.loads, ast.literal_eval):
            try:
                return parse(text)
            except ValueError, SyntaxError, MemoryError, RecursionError:
                continue
    return value


def _empty(value: Any) -> bool:
    return value is None or value == "" or value == [] or value == {}


def _repair_filter(item: Any) -> Any:
    item = _unwrap(item)
    if not isinstance(item, dict):
        return item
    fixed = {key: _unwrap(value) for key, value in item.items()}
    operator = fixed.get("op")
    if isinstance(operator, str):
        fixed["op"] = OPERATORS.get(operator.strip().lower(), operator.strip().lower())
    return fixed


def repair(arguments: dict[str, Any]) -> dict[str, Any]:
    fixed = {key: _unwrap(value) for key, value in arguments.items()}
    for key in LISTS:
        if key in fixed and not _empty(fixed[key]) and not isinstance(fixed[key], list):
            fixed[key] = [fixed[key]]
    if isinstance(fixed.get("filters"), list):
        filters = [_repair_filter(item) for item in fixed["filters"]]
        # A filter without a value restricts nothing: the model filled in a field it didn't need.
        fixed["filters"] = [
            f for f in filters if not (isinstance(f, dict) and _empty(f.get("value")))
        ]
    if isinstance(fixed.get("compare"), dict) and all(map(_empty, fixed["compare"].values())):
        del fixed["compare"]
    fixed = {key: value for key, value in fixed.items() if not _empty(value)}
    _one_place_per_field(fixed)
    return fixed


def _in_one_year(request: dict[str, Any]) -> bool:
    filters = request.get("filters", [])
    return isinstance(filters, list) and any(
        isinstance(f, dict)
        and f.get("field") == "year"
        and f.get("op", "=") == "="
        and not isinstance(f.get("value"), list)
        for f in filters
    )


def _one_place_per_field(request: dict[str, Any]) -> None:
    """The same split asked for twice, or in the wrong one of the two places, is one split."""
    dimensions = request.get("dimensions", [])
    grain = request.get("time_grain")
    if isinstance(grain, str) and grain not in GRAINS:
        # "time_grain": "state" can only mean a row per state. An unknown name is still refused.
        del request["time_grain"]
        dimensions = [*dimensions, *([] if grain in dimensions else [grain])]
    elif grain == "year" or _in_one_year(request):
        # Within one year, a row per month is the same split either way. Over several years it is
        # not (12 rows or 48), so then MetricRequest asks the model which one it means.
        dimensions = [d for d in dimensions if d != grain]
    compare = request.get("compare")
    if isinstance(compare, dict):
        # A comparison already splits by its own dimension and already returns the growth.
        side = compare.get("dimension")
        dimensions = [d for d in dimensions if d != side]
        if side is not None and request.get("time_grain") == side:
            del request["time_grain"]
        request.pop("growth", None)
    if dimensions:
        request["dimensions"] = dimensions
    else:
        request.pop("dimensions", None)
