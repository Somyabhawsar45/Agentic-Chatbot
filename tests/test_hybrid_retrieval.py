"""Hybrid retrieval: keyword search catches exact codes that vector search misses; fusion and reranking."""
from langchain_community.vectorstores import FAISS
from langchain_core.embeddings import Embeddings

from src.langgraphagenticai.rag import hybrid, pdf_rag_utils
from src.langgraphagenticai.rag.hybrid import BM25, rrf, tokenize

PAGES = [
    "Error codes. E101 WAN cable not detected. Check the cable and the modem port.",
    "Error codes. E312 Firmware file failed verification. Do not retry for 1 hour.",
    "Status light. Solid red means a hardware fault. Pulsing white means updating firmware.",
    "Warranty. Clause 9.3 excludes liquids, power surges and drops.",
]


class BlindEmbeddings(Embeddings):
    """Every text gets the same vector: vector search can't tell passages apart (worst case)."""

    def embed_documents(self, texts):
        return [[1.0, 0.0, 0.0] for _ in texts]

    def embed_query(self, text):
        return [1.0, 0.0, 0.0]


def index(conversation_id="cv-hybrid"):
    texts, metadatas = pdf_rag_utils.chunk_pages(PAGES, source="manual.pdf")
    vectorstore = FAISS.from_texts(texts, BlindEmbeddings(), metadatas=metadatas)
    pdf_rag_utils._cache_put(conversation_id, vectorstore)
    return conversation_id


def test_tokenize_keeps_codes_numbers_and_drops_filler_words():
    assert tokenize("What does E312 mean in clause 9.3 of VX2-3?") == ["e312", "mean", "clause", "9.3", "vx2-3"]
    assert tokenize("4,950 nurses") == ["4950", "nurses"]


def test_bm25_ranks_the_passage_with_the_rare_word_first():
    bm25 = BM25(PAGES)
    assert bm25.top("what is E312", 2)[0] == 1
    assert bm25.top("nothing matches zzz", 3) == []


def test_rrf_rewards_passages_found_by_both_searches():
    assert rrf([0, 1, 2], [2, 0, 3])[:2] == [0, 2]


def test_hybrid_finds_exact_codes_where_vector_search_is_blind(monkeypatch):
    monkeypatch.setenv("RETRIEVAL_MODE", "hybrid")
    cid = index()
    assert 2 in [p["page"] for p in pdf_rag_utils.retrieve(cid, "What does error E312 mean?", k=2)]
    assert 4 in [p["page"] for p in pdf_rag_utils.retrieve(cid, "Which clause covers power surges?", k=2)]


def test_reranker_puts_the_best_passage_first(monkeypatch):
    monkeypatch.setenv("RETRIEVAL_MODE", "hybrid_rerank")
    cid = index()
    assert pdf_rag_utils.retrieve(cid, "What does error E312 mean?", k=1)[0]["page"] == 2
    assert pdf_rag_utils.retrieve(cid, "Which clause covers power surges?", k=1)[0]["page"] == 4


def test_dense_mode_is_the_original_pipeline(monkeypatch):
    monkeypatch.setenv("RETRIEVAL_MODE", "dense")
    cid = index()
    passages = pdf_rag_utils.retrieve(cid, "What does error E312 mean?", k=4)
    assert len(passages) == 4                 # still answers, just without keyword help


def test_unknown_mode_falls_back_to_the_default(monkeypatch):
    monkeypatch.setenv("RETRIEVAL_MODE", "something-else")
    assert hybrid.retrieval_mode() == "hybrid_rerank"


def test_reranker_failure_keeps_the_fused_order(monkeypatch):
    class Broken:
        def rerank(self, query, texts):
            raise RuntimeError("model crashed")

    monkeypatch.setattr(hybrid, "_reranker", Broken())
    assert hybrid.rerank("q", ["a", "b", "c"]) == [0, 1, 2]


def test_missing_reranker_model_is_skipped_quietly(monkeypatch):
    monkeypatch.setattr(hybrid, "_reranker", None)
    monkeypatch.setattr(hybrid, "_reranker_failed", True)
    assert hybrid.rerank("q", ["a", "b"]) == [0, 1]
