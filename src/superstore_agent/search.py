"""Searches the company documents: BM25 for exact words, embeddings for meaning, or both.

Vector search alone did best on the test questions (evaluation/reports/retrieval.md), so it is the
default. Keyword search is the fallback when no embedding model is installed.

Each document is split at its headings. A chunk's ID is a hash of its content, so an edited section
gets a new ID and a new vector, and a deleted one disappears with the next start.
"""

import hashlib
import logging
import math
import os
import re
import tempfile
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import numpy as np
from numpy.typing import NDArray

from superstore_agent.data import CSV_PATH

log = logging.getLogger("superstore_agent")

DOCS_PATH = CSV_PATH.parent / "documents"
VECTORS_PATH = CSV_PATH.parents[1] / "var" / "vectors.npz"
EMBEDDING_MODEL = "sentence-transformers/all-MiniLM-L6-v2"

Mode = Literal["keyword", "vector", "hybrid"]
Vectors = NDArray[np.float32]
Embed = Callable[[Sequence[str]], Vectors]


@dataclass(frozen=True)
class Chunk:
    id: str
    source: str
    title: str
    heading: str
    text: str

    @property
    def indexed(self) -> str:
        """The titles are searched too: "Refund method" alone doesn't say what it is about."""
        return f"{self.title}\n{self.heading}\n{self.text}"


def load_chunks(folder: Path = DOCS_PATH) -> list[Chunk]:
    chunks = []
    for path in sorted(folder.glob("*.md")):
        top, *sections = re.split(r"^## ", path.read_text(encoding="utf-8"), flags=re.MULTILINE)
        title = top.strip().removeprefix("# ").split("\n")[0]
        for section in sections:
            heading, _, body = section.partition("\n")
            text = " ".join(body.split())
            digest = hashlib.sha256("\0".join([path.stem, title, heading, text]).encode())
            chunks.append(Chunk(digest.hexdigest()[:16], path.stem, title, heading.strip(), text))
    return chunks


STOPWORDS = frozenset(
    "a an and any are as at be but by can do does for from get has have how i if in into is it its "
    "many much of on or our that the their them there they this to was we what when which who will "
    "with you your".split()
)


def tokens(text: str) -> list[str]:
    """Lowercase words without the commonest ones, and with a plural s removed."""
    words = re.findall(r"[a-z0-9]+", text.lower())
    kept = [w for w in words if w not in STOPWORDS]
    return [w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w for w in kept]


class BM25:
    """The standard keyword ranking: rare words count more, long texts don't win by length."""

    def __init__(self, texts: Sequence[str], k1: float = 1.5, b: float = 0.75) -> None:
        counts = [Counter(tokens(text)) for text in texts]
        lengths = [sum(c.values()) for c in counts]
        average = sum(lengths) / max(len(lengths), 1) or 1
        seen_in = Counter(word for c in counts for word in c)
        self._size = len(counts)
        self._weights: dict[str, list[tuple[int, float]]] = {}
        for i, (count, length) in enumerate(zip(counts, lengths, strict=True)):
            for word, n in count.items():
                idf = math.log(1 + (self._size - seen_in[word] + 0.5) / (seen_in[word] + 0.5))
                weight = idf * n * (k1 + 1) / (n + k1 * (1 - b + b * length / average))
                self._weights.setdefault(word, []).append((i, weight))

    def ranking(self, query: str) -> list[int]:
        """Positions of the texts that share a word with the query, best first."""
        scores: Counter[int] = Counter()
        for word in dict.fromkeys(tokens(query)):
            for i, weight in self._weights.get(word, []):
                scores[i] += weight  # type: ignore[assignment]  # Counter is typed for int
        return sorted(scores, key=lambda i: (-scores[i], i))


def local_embedder() -> Embed | None:
    """all-MiniLM-L6-v2 from the local cache, or None when it isn't installed."""
    try:
        from sentence_transformers import SentenceTransformer

        model = SentenceTransformer(EMBEDDING_MODEL, local_files_only=True)
    except (ImportError, OSError) as error:
        log.warning("no embedding model, so documents are searched by keyword only: %s", error)
        return None

    def embed(texts: Sequence[str]) -> Vectors:
        vectors = model.encode(list(texts), normalize_embeddings=True, show_progress_bar=False)
        return np.asarray(vectors, dtype=np.float32)

    return embed


def _stored(path: Path) -> dict[str, Vectors]:
    if not path.exists():
        return {}
    try:
        with np.load(path, allow_pickle=False) as file:
            if str(file["model"]) != EMBEDDING_MODEL:
                return {}
            return dict(zip(map(str, file["ids"]), file["vectors"], strict=True))
    except (OSError, ValueError, KeyError) as error:
        log.warning("the stored vectors can't be read, so they are computed again: %s", error)
        return {}


def _vectors(chunks: Sequence[Chunk], embed: Embed, path: Path | None) -> Vectors:
    """One vector per chunk. Only new or edited chunks are embedded again."""
    stored = _stored(path) if path else {}
    new = [chunk for chunk in chunks if chunk.id not in stored]
    if new:
        stored |= dict(zip([c.id for c in new], embed([c.indexed for c in new]), strict=True))
    matrix = np.stack([stored[chunk.id] for chunk in chunks])
    if path and new:
        path.parent.mkdir(parents=True, exist_ok=True)
        # Written beside the target and then moved, so a crash never leaves half a file.
        handle, temporary = tempfile.mkstemp(dir=path.parent, suffix=".npz")
        with os.fdopen(handle, "wb") as file:
            ids = np.array([c.id for c in chunks])
            np.savez(file, model=np.array(EMBEDDING_MODEL), ids=ids, vectors=matrix)
        os.replace(temporary, path)
    return matrix


def fuse(rankings: Sequence[Sequence[int]], k: int = 60) -> list[int]:
    """Reciprocal rank fusion. It uses ranks, since BM25 and cosine scores can't be compared."""
    scores: dict[int, float] = {}
    for ranking in rankings:
        for rank, i in enumerate(ranking, 1):
            scores[i] = scores.get(i, 0.0) + 1 / (k + rank)
    return sorted(scores, key=lambda i: (-scores[i], i))


class DocumentIndex:
    def __init__(
        self,
        chunks: Sequence[Chunk],
        embed: Embed | None = None,
        vectors_path: Path | None = None,
    ) -> None:
        self.chunks = list(chunks)
        self._bm25 = BM25([chunk.indexed for chunk in self.chunks])
        self._embed = embed
        self._matrix = _vectors(self.chunks, embed, vectors_path) if embed and chunks else None
        self.version = hashlib.sha256("".join(c.id for c in self.chunks).encode()).hexdigest()[:12]

    @property
    def mode(self) -> Mode:
        return "keyword" if self._matrix is None else "vector"

    def search(self, query: str, limit: int = 4, mode: Mode | None = None) -> list[Chunk]:
        mode = mode or self.mode
        rankings = []
        if mode in ("keyword", "hybrid"):
            rankings.append(self._bm25.ranking(query))
        if mode in ("vector", "hybrid"):
            if self._embed is None or self._matrix is None:
                raise ValueError(f"{mode} search needs an embedding model")
            similarity = self._matrix @ self._embed([query])[0]
            rankings.append([int(i) for i in np.argsort(-similarity, kind="stable")])
        return [self.chunks[i] for i in fuse(rankings)[:limit]]


def open_index(embed: Embed | None = None) -> DocumentIndex:
    return DocumentIndex(load_chunks(), embed or local_embedder(), VECTORS_PATH)
