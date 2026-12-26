"""The same tools for any MCP client, such as Claude Desktop or an editor.

superstore-mcp        talks over stdin and stdout, so the client starts it itself

There is no language model here: the client's own model picks the tools.
"""

import threading
from collections.abc import Callable

import duckdb
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError as McpToolError
from mcp.types import ToolAnnotations

from superstore_agent.errors import ToolError
from superstore_agent.metrics import MetricRequest, MetricsEngine, QueryResult, catalog
from superstore_agent.render import table
from superstore_agent.search import DocumentIndex, open_index
from superstore_agent.sql_tool import run_sql as checked_sql
from superstore_agent.warehouse import connect

# Clients may call tools at the same time, and one database connection serves one query at a time.
LOCK = threading.Lock()
READ_ONLY = ToolAnnotations(read_only_hint=True, open_world_hint=False)


def _shown(compute: Callable[[], QueryResult]) -> str:
    try:
        with LOCK:
            result = compute()
    except ToolError as error:
        raise McpToolError(str(error)) from error
    return f"{table(result)}\n\nSQL:\n{result.sql}\nParameters: {result.parameters}"


def create_server(db: duckdb.DuckDBPyConnection, index: DocumentIndex) -> MCPServer:
    engine = MetricsEngine(db)
    known = catalog()
    server = MCPServer(
        "superstore",
        instructions="Sales of one US retailer, 2014 to 2017, and its synthetic policy documents. "
        "Copy numbers as shown and never calculate: ask a tool for differences and shares.",
    )

    @server.tool(
        annotations=READ_ONLY,
        description="Computes metrics, split and filtered as requested. "
        f"Metrics: {', '.join(known.metrics)}. Dimensions: {', '.join(known.dimensions)}.",
    )
    def query_metrics(request: MetricRequest) -> str:
        return _shown(lambda: engine.query(request))

    @server.tool(
        annotations=READ_ONLY,
        description="Runs one read-only DuckDB SELECT over the tables sales, product, customer, "
        "location and date. Use query_metrics first.",
    )
    def run_sql(sql: str) -> str:
        return _shown(lambda: checked_sql(db, sql))

    @server.tool(
        annotations=READ_ONLY,
        description="Finds passages in the company's policies, definitions, targets and reviews.",
    )
    def search_documents(query: str) -> str:
        found = index.search(query)
        if not found:
            raise McpToolError("No passage matches. Try other words.")
        return "\n\n".join(f"[{c.source}] {c.title}, {c.heading}: {c.text}" for c in found)

    return server


def main() -> None:
    create_server(connect(), open_index()).run()


if __name__ == "__main__":
    main()
