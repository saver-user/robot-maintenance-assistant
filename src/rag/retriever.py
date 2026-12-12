"""混合检索：向量检索（Chroma）+ BM25 关键词检索 → RRF 融合重排。

设计要点：
- 向量检索捕获语义相似（"关节异响" ≈ "减速器磨损"）
- BM25 捕获精确关键词（故障码 "E2001"）
- RRF（Reciprocal Rank Fusion）融合两路结果，使用稳定 chunk_id 去重
- 支持按设备机型（robot_model）与文档类型（doc_type）过滤，避免跨机型误命中
"""

import hashlib
import re

from langchain_core.documents import Document
from loguru import logger
from rank_bm25 import BM25Okapi

from src.config import embedding_ready, settings
from src.rag.vector_store import get_vector_store

# 工业标识符：故障码 E1001/W201、工单 WO-2026-001、资产 RB-014、轴号 1号轴/J1 等
# 归一化大写并加权参与 BM25，避免被单字切分后失去精确匹配能力
_IDENTIFIER_PATTERN = re.compile(
    r"[A-Za-z]+[-_]?\d+(?:[-_]\d+)*|\d+号(?:轴|关节)|[Jj][1-6]\b"
)
_FAULT_CODE_PATTERN = re.compile(r"\b[EeWw]\d{3,4}\b")
_CLEAN_TOKEN_PATTERN = re.compile(r"[\u4e00-\u9fffA-Za-z0-9]+")
_ZH_STOP_CHARS = frozenset("的了是在和与或时中不有也都但就很会要这那个为对把被给让从到上下")
_GENERIC_MODELS = {"", "*", "generic-six-axis", "all"}


def _tokenize_zh(text: str) -> list[str]:
    """工业领域轻量分词：去标点噪声 + 过滤虚词单字 + 连续中文/词组 2-gram + 加权工业标识符。"""
    if not text:
        return []
    tokens: list[str] = []
    for seg in _CLEAN_TOKEN_PATTERN.findall(text):
        seg_lower = seg.lower()
        # 中文单字（过滤高频虚词，保留实义字）
        for ch in seg_lower:
            if "\u4e00" <= ch <= "\u9fff" and ch not in _ZH_STOP_CHARS:
                tokens.append(ch)
        # 段内连续 2-gram（不跨标点拼接）
        if len(seg_lower) >= 2:
            for i in range(len(seg_lower) - 1):
                tokens.append(seg_lower[i : i + 2])
        # 完整英文/数字词（如 robotready / modbus / plc）
        if seg_lower.isascii() and len(seg_lower) >= 2:
            tokens.append(seg_lower)
    # 工业标识符归一化大写并加权（3x），强化故障码与轴号精确召回
    for ident in _IDENTIFIER_PATTERN.findall(text):
        norm = ident.upper()
        tokens.extend((norm, norm, norm))
    return tokens


def _doc_key(doc: Document) -> str:
    chunk_id = doc.metadata.get("chunk_id")
    if chunk_id:
        return str(chunk_id)
    return hashlib.sha256(doc.page_content.encode("utf-8", errors="ignore")).hexdigest()[:16]


def _matches_filters(
    doc: Document, *, robot_model: str | None = None, doc_type: str | None = None
) -> bool:
    if doc_type and doc.metadata.get("doc_type") != doc_type:
        return False
    if robot_model:
        target = robot_model.strip().lower()
        doc_model = str(doc.metadata.get("robot_model", "generic-six-axis")).strip().lower()
        if target not in _GENERIC_MODELS and doc_model not in _GENERIC_MODELS:
            if target != doc_model:
                return False
    return True


class HybridRetriever:
    """向量 + BM25 混合检索器。索引在内存中构建（知识库规模小，毫秒级）。"""

    def __init__(self, corpus: list[Document] | None = None, *, enable_vectors: bool | None = None):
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

    def _vector_search(
        self,
        query: str,
        k: int,
        *,
        robot_model: str | None = None,
        doc_type: str | None = None,
    ) -> list[Document]:
        """向量检索；索引未建或 Embedding 不可用时降级为空，由 BM25 兜底。"""
        if self.store is None:
            return []
        try:
            fetch_k = k * 3 if (robot_model or doc_type) else k
            docs = self.store.similarity_search(query, k=fetch_k)
            filtered = [
                d for d in docs if _matches_filters(d, robot_model=robot_model, doc_type=doc_type)
            ]
            return filtered[:k]
        except Exception as exc:  # noqa: BLE001 - 演示/离线场景需优雅降级
            logger.warning("向量检索不可用，降级为 BM25: {}", exc)
            return []

    def _bm25_search(
        self,
        query: str,
        k: int,
        *,
        robot_model: str | None = None,
        doc_type: str | None = None,
    ) -> list[Document]:
        if self.bm25 is None:
            return []
        scores = self.bm25.get_scores(_tokenize_zh(query))
        ranked = sorted(zip(self.corpus, scores, strict=True), key=lambda x: x[1], reverse=True)
        out: list[Document] = []
        for doc, score in ranked:
            if score <= 0:
                break
            if _matches_filters(doc, robot_model=robot_model, doc_type=doc_type):
                out.append(doc)
                if len(out) >= k:
                    break
        return out

    def retrieve(
        self,
        query: str,
        k: int | None = None,
        *,
        robot_model: str | None = None,
        doc_type: str | None = None,
    ) -> list[Document]:
        """RRF 融合检索，支持设备机型与文档类型过滤。"""
        k = k or settings.top_k
        docs_v = self._vector_search(query, k, robot_model=robot_model, doc_type=doc_type)
        docs_b = self._bm25_search(query, k, robot_model=robot_model, doc_type=doc_type)

        rrf: dict[str, float] = {}
        doc_map: dict[str, Document] = {}

        for docs in (docs_v, docs_b):
            for rank, doc in enumerate(docs):
                key = _doc_key(doc)
                doc_map.setdefault(key, doc)
                rrf[key] = rrf.get(key, 0.0) + 1.0 / (60 + rank + 1)

        # 精确故障码命中加权：当查询明确提到标准故障码（如 E1001）时，
        # 优先提升权威故障码对照表条目，确保首条即给出完整根因与处置基线
        query_codes = {c.upper() for c in _FAULT_CODE_PATTERN.findall(query)}
        if query_codes:
            for key, doc in doc_map.items():
                doc_codes = {c.upper() for c in _FAULT_CODE_PATTERN.findall(doc.page_content)}
                if query_codes & doc_codes:
                    bonus = 0.03 if doc.metadata.get("doc_type") == "fault_code" else 0.01
                    rrf[key] = rrf.get(key, 0.0) + bonus

        fused = sorted(rrf.items(), key=lambda x: x[1], reverse=True)
        return [doc_map[key] for key, _ in fused[:k]]
