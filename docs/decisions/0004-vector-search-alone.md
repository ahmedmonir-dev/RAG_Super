# 4. Vector search alone, not hybrid

**Decision.** Documents are searched with embeddings (all-MiniLM-L6-v2). Keyword search (BM25) is
the fallback when the embedding packages are not installed.

**Evidence.** See `evaluation/reports/retrieval.md`. The plan was hybrid search with a reranker. On
the development questions, vector search put the right section first every time, and mixing in the
keyword ranking pushed some of them down. On the held-out questions the three were close.

**Why the keyword side is weak here.** The questions use everyday words ("send something back") and
the documents use policy words ("return"). Hybrid search tends to pay off with product codes, names
and much larger collections. With 72 short sections, this set can't show that.

**Not tried.** A reranker, because it needs another model and there was almost nothing left to gain.
