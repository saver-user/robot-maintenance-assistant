"""混合检索：向量检索（Chroma）+ BM25 关键词检索 → RRF 融合重排。

设计要点：
- 向量检索捕获语义相似（"关节异响" ≈ "减速器磨损"）
- BM25 捕获精确关键词（故障码 "E2001"）
- RRF（Reciprocal Rank Fusion）融合两路结果，无需调分数权重
"""

import re

from langchain_core.documents import Document
from loguru import logger
from rank_bm25 import BM25Okapi

from src.config import embedding_ready, settings
from src.rag.vector_store import get_vector_store

# 工业标识符：故障码 E1003、工单 WO-2026-001、轴号 1号轴 等
# 作为整体 token 参与 BM25，避免被单字切分后失去精确匹配能力
_IDENTIFIER_PATTERN = re.compile(r"[A-Za-z]+[-_]?\d+(?:[-_]\d+)*|\d+号轴")


def _tokenize_zh(text: str) -> list[str]:
    """轻量分词：中文单字 + 2-gram + 工业标识符整体 token。

    避免引入 jieba 等重型依赖；标识符整体 token 让 E1003 / WO-2026-001
    这类精确关键词在 BM25 中权重更高（对标 P1-4）。
    """
    chars = [c for c in text if not c.isspace()]
    bigrams = [text[i : i + 2] for i in range(len(text) - 1)]
    identifiers = _IDENTIFIER_PATTERN.findall(text)
    return chars + bigrams + identifiers


class HybridRetriever:
    """向量 + BM25 混合检索器。索引在内存中构建（知识库规模小，毫秒级）。"""

    def __init__(self, corpus: list[Document] | None = None, *, enable_vectors: bool | None = None):
        # Embedding key 未就绪时绝不创建向量库：否则 similarity_search 会发起
        # 真实网络请求并卡在超时（回归测试曾因此挂起）。默认按 key 状态自动决定。
        if enable_vectors is None:
            enable_vectors = embedding_ready()
        self.store = get_vector_store() if enable_vectors else None
        self.corpus: list[Document] = []
        self.bm25: BM25Okapi | None = None
        if corpus:
            self.build(corpus)

    def build(self, corpus: list[Document]) -> None:
        """基于文档语料构建 BM25 索引。"""
        self.corpus = corpus
        tokenized = [_tokenize_zh(doc.page_content) for doc in corpus]
        self.bm25 = BM25Okapi(tokenized) if any(tokenized) else None

    def _vector_search(self, query: str, k: int) -> list[Document]:
        """向量检索；索引未建或 Embedding 不可用时降级为空，由 BM25 兜底。"""
        if self.store is None:
            return []
        try:
            return self.store.similarity_search(query, k=k)
        except Exception as exc:  # noqa: BLE001 - 演示/离线场景需优雅降级
            logger.warning("向量检索不可用，降级为 BM25: {}", exc)
            return []

    def _bm25_search(self, query: str, k: int) -> list[Document]:
        if self.bm25 is None:
            return []
        scores = self.bm25.get_scores(_tokenize_zh(query))
        ranked = sorted(zip(self.corpus, scores, strict=True), key=lambda x: x[1], reverse=True)[:k]
        return [doc for doc, s in ranked if s > 0]

    def retrieve(self, query: str, k: int | None = None) -> list[Document]:
        """RRF 融合检索。k 默认取配置 top_k。"""
        k = k or settings.top_k
        docs_v = self._vector_search(query, k)
        docs_b = self._bm25_search(query, k)

        # RRF 融合：score = Σ 1/(60 + rank)
        rrf: dict[str, float] = {}
        doc_map: dict[str, Document] = {}

        for docs in (docs_v, docs_b):
            for rank, doc in enumerate(docs):
                key = doc.page_content[:128]
                doc_map.setdefault(key, doc)
                rrf[key] = rrf.get(key, 0.0) + 1.0 / (60 + rank + 1)

        fused = sorted(rrf.items(), key=lambda x: x[1], reverse=True)
        return [doc_map[key] for key, _ in fused[:k]]
