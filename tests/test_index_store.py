"""Saved document indexes use a plain format (JSON + raw FAISS), never pickle."""
import pytest
from langchain_community.embeddings import DeterministicFakeEmbedding
from langchain_community.vectorstores import FAISS

from src.langgraphagenticai.database import db_utils
from src.langgraphagenticai.rag import index_store, pdf_rag_utils

EMB = DeterministicFakeEmbedding(size=32)


def store():
    return FAISS.from_texts(["Revenue was 4,820 crore.", "The CEO is Anika Rao."], EMB,
                            metadatas=[{"page": 2, "source": "r.pdf"}, {"page": 1, "source": "r.pdf"}])


def test_round_trip_keeps_passages_pages_and_search_results():
    original = store()
    data = index_store.to_bytes(original)
    assert index_store.is_safe_format(data) and b"pickle" not in data
    loaded = index_store.from_bytes(data, EMB)
    assert loaded.index.ntotal == 2
    hit = loaded.similarity_search("Who is the CEO?", k=1)[0]
    assert hit.page_content == original.similarity_search("Who is the CEO?", k=1)[0].page_content
    assert hit.metadata["page"] in (1, 2)


def test_other_bytes_are_refused_by_the_safe_loader():
    with pytest.raises(ValueError):
        index_store.from_bytes(b"\x80\x04 a pickle", EMB)


def test_new_pdf_indexes_are_saved_in_the_safe_format(monkeypatch):
    monkeypatch.setattr(pdf_rag_utils, "get_embeddings", lambda: EMB)
    user = db_utils.create_user("ix", "I", "ix@example.com", "hash")
    cid = db_utils.create_conversation(user, "Chat with PDF", "t")
    pdf_rag_utils.build_index_from_pages(["Page one text about revenue."], cid, filename="a.pdf")
    assert index_store.is_safe_format(db_utils.get_pdf_index(cid))


def test_an_old_pickled_index_is_converted_on_first_load(monkeypatch):
    monkeypatch.setattr(pdf_rag_utils, "get_embeddings", lambda: EMB)
    user = db_utils.create_user("old", "O", "old@example.com", "hash")
    cid = db_utils.create_conversation(user, "Chat with PDF", "t")
    db_utils.save_pdf_index(cid, "old.pdf", store().serialize_to_bytes())     # the old, pickled format
    assert not index_store.is_safe_format(db_utils.get_pdf_index(cid))

    assert pdf_rag_utils.retrieve(cid, "CEO", k=1)                            # still answers
    assert index_store.is_safe_format(db_utils.get_pdf_index(cid))            # and is now stored safely
    assert db_utils.get_pdf_filename(cid) == "old.pdf"
