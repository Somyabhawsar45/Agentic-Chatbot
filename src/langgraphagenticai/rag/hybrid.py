"""
Hybrid retrieval for Ask Your Docs: keyword search + vector search, then a reranker.

Vector search (FAISS) finds passages that MEAN the same as the question, but it is weak on exact
tokens: an error code like "E312", a clause number like "9.3", a name or a year. BM25 keyword
search is strong exactly there. The two ranked lists are merged with Reciprocal Rank Fusion, and
a small cross-encoder (MiniLM, run locally with ONNX: free, no API) reads the question together
with each candidate passage and puts the best ones first.

RETRIEVAL_MODE picks the pipeline: "hybrid_rerank" (default), "hybrid" or "dense" (the old one).
"""
import math
import os
import re
import threading
from collections import Counter

RERANK_MODEL = "Xenova/ms-marco-MiniLM-L-6-v2"
CANDIDATES = 20        # taken from each of vector and keyword search
RERANK_TOP = 8         # fused candidates the reranker reads (~0.25 s for 8 on a laptop CPU; 12 was no better)
RRF_K = 60             # standard Reciprocal Rank Fusion constant

_TOKEN = re.compile(r"[a-z0-9]+(?:[.\-][a-z0-9]+)*")
_STOPWORDS = frozenset(
    "a an and are as at be by did do does for from had has have how i in is it its of on or "
    "the this to was were what when where which who why will with".split()
)

_reranker = None
_reranker_failed = False
_reranker_lock = threading.Lock()


def retrieval_mode() -> str:
    mode = os.getenv("RETRIEVAL_MODE", "hybrid_rerank").strip().lower()
    return mode if mode in ("dense", "hybrid", "hybrid_rerank") else "hybrid_rerank"


def tokenize(text: str) -> list:
    """Lowercase words, keeping codes and numbers whole: 'E312', '9.3', 'VX2-3', '4,950' -> '4950'."""
    text = re.sub(r"(?<=\d),(?=\d)", "", (text or "").lower())
    return [t for t in _TOKEN.findall(text) if t not in _STOPWORDS]


class BM25:
    """Okapi BM25 over a fixed list of passages (built once per document index, then cached)."""

    def __init__(self, texts: list, k1: float = 1.5, b: float = 0.75):
        self.k1, self.b = k1, b
        self.docs = [Counter(tokenize(t)) for t in texts]
        self.lengths = [sum(d.values()) for d in self.docs]
        self.avg_length = (sum(self.lengths) / len(self.lengths)) if self.lengths else 0.0
        df = Counter(term for d in self.docs for term in d)
        n = len(self.docs)
        self.idf = {term: math.log(1 + (n - freq + 0.5) / (freq + 0.5)) for term, freq in df.items()}

    def scores(self, query: str) -> list:
        terms = tokenize(query)
        out = []
        for doc, length in zip(self.docs, self.lengths, strict=True):
            score = 0.0
            norm = self.k1 * (1 - self.b + self.b * length / (self.avg_length or 1))
            for term in terms:
                tf = doc.get(term)
                if tf:
                    score += self.idf[term] * tf * (self.k1 + 1) / (tf + norm)
            out.append(score)
        return out

    def top(self, query: str, n: int) -> list:
        """Indexes of the n best passages (only those sharing at least one word with the query)."""
        scores = self.scores(query)
        ranked = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)
        return [i for i in ranked[:n] if scores[i] > 0]


def rrf(*rankings, k: int = RRF_K) -> list:
    """Reciprocal Rank Fusion: lists of passage indexes -> one list, best first."""
    fused: dict[int, float] = {}
    for ranking in rankings:
        for rank, index in enumerate(ranking):
            fused[index] = fused.get(index, 0.0) + 1.0 / (k + rank + 1)
    return sorted(fused, key=lambda index: fused[index], reverse=True)


def get_reranker():
    """The local cross-encoder, loaded once (None if it can't be loaded: retrieval then skips reranking)."""
    global _reranker, _reranker_failed
    if _reranker is not None or _reranker_failed:
        return _reranker
    with _reranker_lock:
        if _reranker is None and not _reranker_failed:
            try:
                from fastembed.rerank.cross_encoder import TextCrossEncoder
                extra = {"cache_dir": os.environ["FASTEMBED_CACHE_PATH"]} if os.getenv("FASTEMBED_CACHE_PATH") else {}
                _reranker = TextCrossEncoder(model_name=RERANK_MODEL, **extra)
            except Exception:
                _reranker_failed = True
    return _reranker


def rerank(query: str, texts: list) -> list:
    """Positions of `texts`, most relevant to the query first (original order if no reranker)."""
    model = get_reranker()
    if model is None or len(texts) < 2:
        return list(range(len(texts)))
    try:
        scores = list(model.rerank(query, texts))
    except Exception:
        return list(range(len(texts)))
    return sorted(range(len(texts)), key=lambda i: scores[i], reverse=True)
