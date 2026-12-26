# Superstore Analytics Agent

Ask questions about four years of retail sales in plain English. A language model picks the tool,
**code computes every number**, and each answer comes with its table, SQL and sources. It runs
entirely on a laptop with a free local model.

The first version ([legacy/](legacy/README.md)) was a course RAG project: it turned sales rows into
sentences and let a small model read numbers out of search results. Asked for the number of orders
in 2017, it counted the ones it could see and said 10. There were 1,687.

## Before and after

The same questions, held out during development and run once on the finished agent:

| | Original RAG | This agent |
|---|---|---|
| Questions about the numbers (54), fully correct | 20% (12% to 33%) | **85%** (73% to 92%) |
| Questions about documents (11), fully correct | no documents | 55% (28% to 79%) |
| Median time per answer (11 development questions, idle laptop) | 61.5 s | 43.1 s |

Brackets are 95% intervals. The scorer uses fixed rules, with no AI judge, and the reference answers
are SQL over the raw data. Full reports: [legacy](evaluation/reports/legacy.md),
[agent](evaluation/reports/agent_qwen3.5_4b.md), [document search](evaluation/reports/retrieval.md),
[timing](evaluation/reports/latency.md).

Two things changed at once, the design and the model (`llama3.2:3b` to `qwen3.5:4b`). With the old
model, the new design did no better than the original. See the
[case study](docs/case-study.md#what-the-numbers-do-not-say).

## How it works

```mermaid
flowchart LR
    Q[Question] --> C{Answer cache}
    C -- hit --> A
    C -- miss --> M[Model picks a tool]
    M --> QM[query_metrics<br/>typed request to SQL]
    M --> SQL[run_sql<br/>checked, read-only]
    M --> D[search_documents<br/>with citations]
    M --> R[ask back or refuse]
    QM --> DB[(DuckDB)]
    SQL --> DB
    DB --> W[Model writes the answer]
    D --> W
    W --> N{Is every number<br/>in a tool result?}
    N -- no, once --> W
    N -- no, twice --> T[Table without prose]
    N -- yes --> A[Answer, table, SQL, sources]
```

| Part | File |
|---|---|
| Agent loop, at most six model calls | [agent.py](src/superstore_agent/agent.py) |
| Metric definitions, the only place where "margin" is defined | [metrics.yaml](src/superstore_agent/metrics.yaml) |
| Typed request to SQL | [metrics.py](src/superstore_agent/metrics.py) |
| Checked free SQL | [sql_tool.py](src/superstore_agent/sql_tool.py) |
| Document search | [search.py](src/superstore_agent/search.py) |
| Number check | [render.py](src/superstore_agent/render.py) |
| Answer cache, conversations, limits | [service.py](src/superstore_agent/service.py) |
| Web API and page | [api.py](src/superstore_agent/api.py) |
| The same tools over MCP | [mcp_server.py](src/superstore_agent/mcp_server.py) |
| Questions, scorer and reports | [evaluation/](evaluation) |

Why it is built this way: [docs/decisions/](docs/decisions).

## Run it

Python 3.14 and [Ollama](https://ollama.com).

```bash
python -m venv .venv
.venv\Scripts\activate            # macOS/Linux: source .venv/bin/activate
pip install -r requirements-dev.txt -r requirements-search.txt -e .
ollama pull qwen3.5:4b            # 3.3 GB
superstore-web                    # then open http://127.0.0.1:8000
```

`requirements-search.txt` adds embedding search and is large. Without it, documents are searched by
keyword.

```bash
python -m pytest                                              # needs no model
python -m evaluation.run --system agent:qwen3.5:4b --split dev
python -m evaluation.retrieval
```

`superstore-mcp` starts the MCP server over stdin and stdout, for clients such as Claude Desktop.

`docker compose up` is meant to start the app and Ollama together. The files are written, but the
images have **not been built or run yet**.

## Data

- **Sales:** the public Sample Superstore dataset, 9,994 order lines from 2014 to 2017.
- **Documents:** the 23 files in `data/documents/` are **synthetic**. They were written for this
  project, because the company is fictional and has no real policies.

## Known limits

- An answer takes most of a minute on a laptop, and one question is answered at a time.
- The number check proves that a number came from a tool, not that the tool was asked the right thing.
- "Who are our top customers?" is answered by sales instead of asking "by sales or by profit?"
- On the held-out questions, 4 of 54 answers were wrong and stated as if they were right.
- Document questions are clearly weaker: 6 of 11 correct.
- Questions that need a rule from a document and then a calculation are the weakest kind.
- The questions and answer keys were written by the people who built the system.

## Authors

Ahmed M. Monir and Beshoy M. Botros
