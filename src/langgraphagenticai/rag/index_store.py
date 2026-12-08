"""
Saving FAISS indexes without pickle.

LangChain's FAISS.serialize_to_bytes() pickles the passages, and loading a pickle can run code:
anyone able to write a crafted blob into the database could then run code on the server.
Netra's own format holds only plain data:

    MAGIC | 8-byte length | JSON {"ids": [...], "docs": {id: {"text", "metadata"}}} | raw FAISS index

Indexes saved by older versions (pickled) can still be opened once; callers re-save them in this
format right away, so each old blob is unpickled at most one time.
"""
import json
import struct

MAGIC = b"NETRA-FAISS-1\n"


def is_safe_format(data: bytes) -> bool:
    return bytes(data[: len(MAGIC)]) == MAGIC


def to_bytes(vectorstore) -> bytes:
    import faiss

    count = vectorstore.index.ntotal
    ids = [str(vectorstore.index_to_docstore_id[i]) for i in range(count)]
    docs = {}
    for i in range(count):
        doc = vectorstore.docstore.search(vectorstore.index_to_docstore_id[i])
        docs[ids[i]] = {"text": doc.page_content, "metadata": dict(doc.metadata or {})}
    meta = json.dumps({"ids": ids, "docs": docs}, ensure_ascii=False).encode("utf-8")
    index = faiss.serialize_index(vectorstore.index).tobytes()
    return MAGIC + struct.pack(">Q", len(meta)) + meta + index


def from_bytes(data: bytes, embeddings):
    """Rebuild the vector store from to_bytes() output. Raises ValueError for any other format."""
    import faiss
    import numpy as np
    from langchain_community.docstore.in_memory import InMemoryDocstore
    from langchain_community.vectorstores import FAISS
    from langchain_core.documents import Document

    data = bytes(data)
    if not is_safe_format(data):
        raise ValueError("Not a Netra index")
    start = len(MAGIC)
    (meta_len,) = struct.unpack(">Q", data[start:start + 8])
    meta = json.loads(data[start + 8:start + 8 + meta_len].decode("utf-8"))
    index = faiss.deserialize_index(np.frombuffer(data[start + 8 + meta_len:], dtype=np.uint8))
    ids = meta["ids"]
    docstore = InMemoryDocstore({
        doc_id: Document(page_content=d["text"], metadata=d.get("metadata") or {})
        for doc_id, d in meta["docs"].items()
    })
    return FAISS(embedding_function=embeddings, index=index, docstore=docstore,
                 index_to_docstore_id=dict(enumerate(ids)))


def load(data: bytes, embeddings):
    """
    Open a saved index. Returns (vectorstore, needs_resave): needs_resave is True for an index in the
    old pickled format, which the caller should save again with to_bytes().
    """
    if is_safe_format(data):
        return from_bytes(data, embeddings), False
    from langchain_community.vectorstores import FAISS
    # written by an older version of this app (never by a visitor), converted right after loading
    return FAISS.deserialize_from_bytes(bytes(data), embeddings, allow_dangerous_deserialization=True), True
