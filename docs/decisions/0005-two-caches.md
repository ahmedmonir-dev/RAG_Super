# 5. Two caches, both in memory

| Cache | Key | Saves |
|---|---|---|
| Query results (`metrics.py`) | the structured request | milliseconds, and shares results between different wordings |
| Whole answers (`service.py`) | question, earlier turns, model, prompt hash, data version, document version | the whole model run |

**Why these keys.** Anything that could change the answer is part of the key, so new data, an edited
prompt or an edited document can never return an old answer. Nothing has to be cleared by hand.

**What is not cached.** Failures, so that a second try is a real one. The evaluation never uses the
answer cache.

**Why not Redis.** There is one process. A shared cache makes sense once there are several.

**Why not a semantic cache.** "Sales in 2016" and "sales in 2017" are nearly the same to an
embedding, and a cached answer to the wrong one would be a confident wrong number.
