import asyncio

from mcp import Client

from superstore_agent.mcp_server import create_server
from superstore_agent.search import DocumentIndex, load_chunks


def run(db, name, arguments):
    async def go():
        async with Client(create_server(db, DocumentIndex(load_chunks()))) as client:
            names = {tool.name for tool in (await client.list_tools()).tools}
            assert names == {"query_metrics", "run_sql", "search_documents"}
            return await client.call_tool(name, arguments)

    result = asyncio.run(go())
    return result.is_error, result.content[0].text


def test_metrics_come_with_their_sql(db):
    failed, text = run(db, "query_metrics", {"request": {"metrics": ["orders"]}})
    assert not failed and "5,009" in text and "count(distinct" in text


def test_attacks_are_refused_here_too(db):
    failed, text = run(
        db, "run_sql", {"sql": "select * from read_csv('data/Sample_Superstore.csv')"}
    )
    assert failed and "read_csv" in text


def test_documents_can_be_searched(db):
    failed, text = run(db, "search_documents", {"query": "return window technology"})
    assert not failed and "[returns-policy]" in text
