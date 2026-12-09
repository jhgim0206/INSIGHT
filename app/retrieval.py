"""검수 문법 자료 FAISS 검색 (C2 검색 단계).

- OpenAI 임베딩(text-embedding-3-small) 또는 키가 없을 때 쓰는 로컬 문자 n-gram 임베딩
- 코사인 유사도(정규화 벡터 + 내적) Top-k, 점수 기준 미달 시 근거 없음
"""
import hashlib
import json
import re
from dataclasses import dataclass
from typing import Optional

import faiss
import numpy as np

from . import config


@dataclass
class Doc:
    id: str
    tag: str
    level: str
    title: str
    text: str


@dataclass
class Hit:
    doc: Doc
    score: float


def load_docs() -> tuple[str, list[Doc]]:
    data = json.loads((config.CONTENT_DIR / "grammar_docs.json").read_text(encoding="utf-8"))
    return data["version"], [Doc(**d) for d in data["docs"]]


class LocalEmbedder:
    """키 없이 동작하는 해시 기반 문자 n-gram 임베딩 (시연·테스트용)."""
    name = "local-ngram"
    dim = 1024

    def embed(self, texts: list[str]) -> tuple[np.ndarray, int]:
        out = np.zeros((len(texts), self.dim), dtype="float32")
        for i, t in enumerate(texts):
            t = re.sub(r"\s+", " ", t.lower())
            words = re.findall(r"[a-z]+|[가-힣]+|\d+", t)
            feats = words + [t[j:j + 3] for j in range(max(0, len(t) - 2))]
            for f in feats:
                h = int(hashlib.md5(f.encode()).hexdigest()[:8], 16)
                out[i, h % self.dim] += 1.0 if len(f) == 3 else 2.0
        faiss.normalize_L2(out)
        return out, 0


class OpenAIEmbedder:
    name = "openai"

    def __init__(self, client):
        self.client = client

    def embed(self, texts: list[str]) -> tuple[np.ndarray, int]:
        res = self.client.embeddings.create(model=config.OPENAI_EMBEDDING_MODEL, input=texts)
        arr = np.array([d.embedding for d in res.data], dtype="float32")
        faiss.normalize_L2(arr)
        tokens = getattr(res.usage, "total_tokens", 0) if res.usage else 0
        return arr, tokens


class Retriever:
    def __init__(self, embedder, min_score: float):
        self.embedder = embedder
        self.min_score = min_score
        self.version, self.docs = load_docs()
        self.by_id = {d.id: d for d in self.docs}
        vecs, _ = embedder.embed([f"{d.title}\n{d.text}" for d in self.docs])
        self.index = faiss.IndexFlatIP(vecs.shape[1])
        self.index.add(vecs)

    def search(self, query: str, tags: Optional[list[str]] = None,
               k: int = config.RETRIEVAL_TOP_K) -> tuple[list[Hit], int]:
        """자료 범위(tags) 안에서 기준 점수 이상인 근거 Top-k."""
        qv, tokens = self.embedder.embed([query])
        scores, idx = self.index.search(qv, len(self.docs))
        hits = []
        for s, i in zip(scores[0], idx[0]):
            if i < 0:
                continue
            d = self.docs[i]
            if tags and d.tag not in tags:
                continue
            if s < self.min_score:
                continue
            hits.append(Hit(d, float(s)))
            if len(hits) >= k:
                break
        return hits, tokens


def build_retriever(openai_client=None) -> Retriever:
    backend = config.EMBEDDING_BACKEND
    if backend == "auto":
        backend = "openai" if (openai_client is not None and config.OPENAI_API_KEY) else "local"
    if backend == "openai":
        return Retriever(OpenAIEmbedder(openai_client), config.MIN_SCORE_OPENAI)
    return Retriever(LocalEmbedder(), config.MIN_SCORE_LOCAL)
