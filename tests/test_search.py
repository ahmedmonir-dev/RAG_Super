import numpy as np
import pytest

from superstore_agent.search import BM25, Chunk, DocumentIndex, fuse, load_chunks, tokens

POLICY = """# Returns policy

## Return window

Customers have 30 days.

## Refund method

Money goes back to the card.
"""


def embedder(calls=None):
    """Counts letters: meaningless, but it gives equal texts equal vectors."""

    def embed(texts):
        if calls is not None:
            calls.extend(texts)
        rows = [[text.lower().count(c) + 0.01 for c in "abcdefghijklmnop"] for text in texts]
        matrix = np.array(rows, dtype=np.float32)
        return matrix / np.linalg.norm(matrix, axis=1, keepdims=True)

    return embed


def write(folder, text=POLICY):
    (folder / "returns-policy.md").write_text(text, encoding="utf-8")
    return load_chunks(folder)


def test_documents_are_split_at_their_headings(tmp_path):
    first, second = write(tmp_path)
    assert (first.source, first.title, first.heading) == (
        "returns-policy",
        "Returns policy",
        "Return window",
    )
    assert second.text == "Money goes back to the card."


def test_an_edit_changes_only_that_id_and_embeds_only_that_section(tmp_path):
    vectors, calls = tmp_path / "vectors.npz", []
    before = write(tmp_path)
    DocumentIndex(before, embedder(calls), vectors)
    assert len(calls) == 2
    after = write(tmp_path, POLICY.replace("30 days", "60 days"))
    assert before[0].id != after[0].id and before[1].id == after[1].id
    index = DocumentIndex(after, embedder(calls), vectors)
    assert len(calls) == 3 and "60 days" in calls[-1]
    assert index.search("days", 1, "keyword")[0].text == "Customers have 60 days."


def test_a_deleted_section_is_gone_from_the_index_and_the_file(tmp_path):
    vectors = tmp_path / "vectors.npz"
    DocumentIndex(write(tmp_path), embedder(), vectors)
    shorter = write(tmp_path, POLICY.split("## Refund")[0])
    index = DocumentIndex(shorter, embedder(), vectors)
    assert [c.heading for c in index.search("card refund money")] == ["Return window"]


def test_a_damaged_vector_file_is_built_again(tmp_path):
    vectors = tmp_path / "vectors.npz"
    vectors.write_bytes(b"not a file")
    assert DocumentIndex(write(tmp_path), embedder(), vectors).mode == "vector"


def test_bm25_prefers_rare_words_and_ignores_common_ones():
    index = BM25(["the discount on tables", "the discount on chairs", "warranty for copiers"])
    assert index.ranking("discount for tables")[0] == 0
    assert index.ranking("what is the") == []
    assert tokens("Policies, Tables & glass") == ["policie", "table", "glass"]


def test_fusion_rewards_agreement():
    assert fuse([[1, 2, 3], [2, 3, 1]])[0] == 2


def test_without_a_model_it_searches_by_keyword(tmp_path):
    index = DocumentIndex(write(tmp_path))
    assert index.mode == "keyword"
    assert index.search("refund")[0].heading == "Refund method"
    with pytest.raises(ValueError, match="embedding model"):
        index.search("refund", mode="vector")


def test_an_empty_index_finds_nothing():
    assert DocumentIndex([]).search("anything") == []


def test_the_real_documents_load_with_unique_ids():
    chunks = load_chunks()
    assert len(chunks) > 60 and len({c.id for c in chunks}) == len(chunks)
    assert all(isinstance(c, Chunk) and c.text for c in chunks)
