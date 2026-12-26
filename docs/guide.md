# Guide: try it, understand it, explain it

## 1. Try it (5 minutes)

Ollama must be running. In a terminal in this folder:

```powershell
.venv\Scripts\python -m superstore_agent.api
```

Starting takes about 20 seconds. Then open http://127.0.0.1:8000. Each answer takes up to a minute or so. Try these in order:

| Ask | What to notice |
|---|---|
| What were total sales in 2017? | Open the SQL under the answer. The model did not write the number, the database did. |
| And in the West? | A follow-up: it keeps 2017 and adds the region. |
| Which sub-categories lose money? | A chart and a table. |
| Can I return an opened software box? | It answers from a document and names it. |
| How many products were returned in 2016? | It refuses, because the data has nothing on returns. The old version made up a number. |
| Click New conversation, then ask the first question again | It comes back at once, marked "from the cache". Earlier turns are part of the cache key, so inside a long conversation it would be a new question. |

Stop it with Ctrl+C. Each question also prints one log line in that terminal.

## 2. Old and new, side by side

| | Old | New |
|---|---|---|
| Where numbers come from | The model reads them out of search results | SQL over all rows |
| What the model does | Everything | Picks a tool, explains the result |
| Search (RAG) | For sales figures, where it can't work | For policies and reviews, where it does |
| Wrong number in the answer | Nobody notices | Sent back once, then only the table is shown |
| Question the data can't answer | Discouraged from saying so | Refuses |
| Follow-up questions | Pastes the earlier chat text into the prompt | Reuses the last structured request |
| Caching | None | Query results and whole answers |
| Logging | None | One line per question: ID, tools, tokens, times, prompt version |
| Use | Command line | Web page, API, MCP server |
| Proof | 11 answers read by eye | 157 questions with fixed scoring, 65 of them held out |
| Tests | None | More than 500, without needing a model |

## 3. The ideas, in plain words

**Tool calling.** The model can't run anything. It gets a list of tools with their inputs, and replies
"call `query_metrics` with sales, year 2017". My code runs that and hands back the result. The loop
goes round until the model writes an answer, at most six times.

**Semantic layer.** One file defines what sales, profit and margin mean. The model picks names from
it, so it can't invent a wrong formula.

**Number check (grounding).** Every number in the answer must appear in a tool result. If not, the
answer goes back once with the bad number named.

**Caching.** Two dictionaries in memory with a size limit and an expiry time. One stores query
results by structured request. The other stores whole answers. Its key includes the question, the
conversation, the model, the prompt, the data and the documents, so any change gives a new key and an
old answer can't come back.

**Logging.** Each question gets an ID and one JSON line. It leaves out the question's text, for
privacy.

**Embeddings.** Text turned into a list of numbers, so that similar meanings are close together. "Send
something back" finds the returns policy without sharing a word with it.

**Held-out questions.** Like exam questions you did not practise on. If I had tuned on them, a good
score would prove nothing.

**MCP.** A standard way to offer tools to AI apps. Any client that speaks it can use these tools.

## 4. Questions to expect

**Why not just use a better RAG setup?**
Totals need every row, and search returns the most similar ones. The missing rows never reach the
model, so a better embedding can't fix it.

**Why not let the model write SQL?**
It can, for unusual questions, through a checked read-only tool. For normal ones, a typed request is
safer: a wrong formula in free SQL still returns a number that looks right.

**How do you stop SQL injection or a harmful query?**
In `query_metrics`, values are parameters and names come from a fixed list. In `run_sql`, a parser
allows one SELECT over listed tables, and the connection is read-only, without file or network access.

**How do you know it got better?**
The same held-out questions, run once on each system: 20% before, 85% after. Then say the
honest part: the model changed as well as the design.

**Was it the design or the model?**
Both. With the old model, the new design scored about the same as the old system, because that model
can't call tools reliably. I have not run the old design with the new model, so I can't split the gain.

**What does your number check miss?**
A true number for the wrong question. It gave a four-year margin when asked about 2017. I added a
check for years, but in general only the test set finds these.

**Why no LangChain or LangGraph?**
The loop is short. The hard parts were the checks, and a framework does not provide them.

**Why vector search and not hybrid?**
I measured three versions. Hybrid was worse on the development questions, so I left it out.

**Why not cache by similar meaning?**
"Sales in 2016" and "sales in 2017" are almost identical to an embedding. It would return the wrong
year with confidence.

**How would you take it to production?**
A faster hosted model or a GPU, a shared cache such as Redis, sign-in, proper tracing, and real users'
questions added to the test set.

**You got 94% on development and 85% held out. Why?**
I fixed mistakes I could see in the development questions, so that score is flattering. 85% is the
honest one, and with 54 questions the true value could be anywhere from 73% to 92%.

**What is still weak?**
Document questions (55% held out), refusing questions the data can't answer (3 of 5 held out), unclear
questions, questions that need a policy and a calculation together, and speed.

## 5. What to read, in this order

1. `src/superstore_agent/metrics.yaml`: what the numbers mean
2. `src/superstore_agent/prompts/agent_v2.md`: what the model is told
3. `src/superstore_agent/agent.py`: the loop
4. `src/superstore_agent/render.py`: the number check
5. `evaluation/scoring.py`: how answers are graded
6. `docs/decisions/`: why each choice was made

## 6. CV bullets

Every figure comes from a report in `evaluation/reports/`.

- Rebuilt a retrieval-only analytics chatbot as a tool-calling agent, raising fully correct answers on
  54 held-out questions from 20% to 85% by moving all calculation into SQL and
  choosing a local 4B model that calls tools reliably, at no cost per question.
- Built an evaluation suite of 157 questions with SQL reference answers, deterministic scoring and 95%
  confidence intervals, and used it to choose the model and the search method.
- Added checks that reject any number not found in a tool result, two-layer SQL safety, versioned
  prompts, caching, structured logs, a streaming FastAPI service and an MCP server, covered by more
  than 500 tests.
