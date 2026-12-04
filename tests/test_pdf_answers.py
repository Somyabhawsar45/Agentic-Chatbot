"""Ask Your Docs: table-of-contents lines are ignored and whole-document questions see the whole document."""
from langchain_community.vectorstores import FAISS
from langchain_core.embeddings import DeterministicFakeEmbedding
from langchain_core.messages import AIMessage, HumanMessage

from src.langgraphagenticai.nodes.pdf_rag_node import PdfRagNode, is_whole_document_question
from src.langgraphagenticai.rag import pdf_rag_utils

TOC_PAGE = "Contents\nFeatures ........................ 34\nFavorite Apps ........ 34\nLog Viewer ……… 48"


def test_toc_lines_are_dropped_when_indexing():
    texts, metas = pdf_rag_utils.chunk_pages([TOC_PAGE, "Real content about installing the client."])
    joined = "\n".join(texts)
    assert "Features" not in joined and "Log Viewer" not in joined
    assert "installing the client" in joined
    assert pdf_rag_utils.looks_like_toc(TOC_PAGE)
    assert not pdf_rag_utils.looks_like_toc("A normal paragraph. It ends here.")


def _index(texts, pages, cid="77"):
    vs = FAISS.from_texts(texts, DeterministicFakeEmbedding(size=32),
                          metadatas=[{"page": p, "source": "m.pdf"} for p in pages])
    pdf_rag_utils._cache_put(cid, vs)
    return cid


def test_retrieve_skips_toc_passages_from_old_indexes():
    cid = _index([TOC_PAGE, "Install the client from the portal.", "Sign in with your company account."], [2, 5, 9])
    pages = [p["page"] for p in pdf_rag_utils.retrieve(cid, "Features", k=2)]
    assert 2 not in pages and len(pages) == 2


def test_document_passages_are_beginning_and_end_in_page_order():
    texts = [f"Section {i} text." for i in range(1, 13)]
    cid = _index(texts, list(range(1, 13)))
    pages = [p["page"] for p in pdf_rag_utils.document_passages(cid, first=3, last=2)]
    assert pages == [1, 2, 3, 11, 12]


def test_whole_document_questions_are_recognised():
    for q in ("explain me the conclusion in simple words", "Summarize this document in 5 bullet points",
              "what is this pdf about?", "key takeaways?", "tl;dr"):
        assert is_whole_document_question(q), q
    for q in ("How do I install the client?", "What does page 4 say about pricing?"):
        assert not is_whole_document_question(q), q


def test_conclusion_question_gets_the_end_of_the_document(fake_llm_factory):
    texts = [f"Chapter {i}: setup details." for i in range(1, 10)] + ["Final words: the product is ready to deploy."]
    cid = _index(texts, list(range(1, 11)))
    llm = fake_llm_factory(lambda messages, bound: AIMessage(content="It ends by saying it is ready (p. 10)."))
    out = PdfRagNode(llm, cid).process({"messages": [HumanMessage(content="explain the conclusion")]})
    system = llm.calls[-1][0][0].content
    assert "Final words" in system and "page 10" in system
    assert any(p["page"] == 10 for p in out["citations"])
