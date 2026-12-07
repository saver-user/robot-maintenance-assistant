"""知识入库流水线：解析 → 切分 → 向量化 → Chroma 持久化。

支持 data/knowledge/ 下的三类来源：
- *.md / *.txt        : 手册与规程文本（按标题+段落切分）
- fault_codes.json    : 故障码对照表（每条展开为一条文档，保留结构化字段）
- work_orders.json    : 历史工单（脱敏样例，供检索与备件查询）
"""

import json
from pathlib import Path

from langchain_core.documents import Document
from loguru import logger

from src.config import settings
from src.rag.vector_store import get_vector_store


def _load_text_docs() -> list[Document]:
    """加载 md/txt 手册文档。"""
    docs: list[Document] = []
    for pattern in ("*.md", "*.txt"):
        for fp in Path(settings.knowledge_dir).glob(pattern):
            text = fp.read_text(encoding="utf-8")
            docs.append(
                Document(
                    page_content=text,
                    metadata={"source": fp.name, "page": 1, "doc_type": "manual"},
                )
            )
    return docs


def _load_fault_code_docs() -> list[Document]:
    """故障码表：每条故障码展开为一条可检索文档。"""
    fp = Path(settings.knowledge_dir) / "fault_codes.json"
    if not fp.exists():
        return []
    records = json.loads(fp.read_text(encoding="utf-8"))
    docs = []
    for rec in records:
        content = (
            f"故障码 {rec['code']}（{rec['severity']}）\n"
            f"现象：{rec['symptom']}\n"
            f"类别：{rec['category']}\n"
            f"可能原因：{'；'.join(rec['causes'])}\n"
            f"处理措施：{'；'.join(rec['actions'])}"
        )
        docs.append(
            Document(
                page_content=content,
                metadata={
                    "source": fp.name,
                    "page": None,
                    "doc_type": "fault_code",
                    "code": rec["code"],
                },
            )
        )
    return docs


def _load_work_order_docs() -> list[Document]:
    """历史工单：每单展开为一条文档（经验沉淀）。"""
    fp = Path(settings.knowledge_dir) / "work_orders.json"
    if not fp.exists():
        return []
    records = json.loads(fp.read_text(encoding="utf-8"))
    docs = []
    for rec in records:
        content = (
            f"历史工单 {rec['order_id']}（{rec['robot_model']}）\n"
            f"故障描述：{rec['fault_description']}\n"
            f"实际原因：{rec['actual_cause']}\n"
            f"处理措施：{rec['resolution']}\n"
            f"耗时：{rec['duration']}，更换备件：{'、'.join(rec.get('spare_parts', [])) or '无'}"
        )
        docs.append(
            Document(
                page_content=content,
                metadata={
                    "source": fp.name,
                    "page": None,
                    "doc_type": "work_order",
                    "order_id": rec["order_id"],
                },
            )
        )
    return docs


def chunk_documents(docs: list[Document]) -> list[Document]:
    """简单段落级切分（手册类长文档按空行+标题切；短文档保持整条）。"""
    from src.config import settings as st

    chunked: list[Document] = []
    for doc in docs:
        if len(doc.page_content) <= st.chunk_size:
            chunked.append(doc)
            continue
        parts = [p.strip() for p in doc.page_content.split("\n\n") if p.strip()]
        buf, buf_len = "", 0
        for part in parts:
            if buf_len + len(part) > st.chunk_size and buf:
                chunked.append(
                    Document(page_content=buf, metadata={**doc.metadata})
                )
                buf, buf_len = part, len(part)
            else:
                buf = f"{buf}\n\n{part}" if buf else part
                buf_len = len(buf)
        if buf:
            chunked.append(Document(page_content=buf, metadata={**doc.metadata}))
    return chunked


def load_raw_documents() -> list[Document]:
    """加载全部原始文档（未切分），带完整 metadata。"""
    return (
        _load_text_docs()
        + _load_fault_code_docs()
        + _load_work_order_docs()
    )


def load_knowledge_corpus() -> list[Document]:
    """构建统一知识语料（切分 + 完整 metadata）。

    RAG 入库与 Agent 检索必须共用本函数，保证同一份文档在向量库与
    BM25 中拥有相同的 page_content 与 doc_type，否则 RRF 融合的内容键
    无法对齐，且按 doc_type 过滤的工具会失效。
    """
    return chunk_documents(load_raw_documents())


def run_ingestion() -> dict:
    """全量入库（幂等：先清空集合再写入）。返回统计信息。"""
    store = get_vector_store()
    store.delete_collection()

    raw = load_raw_documents()
    chunks = chunk_documents(raw)
    if not chunks:
        raise RuntimeError(
            f"知识目录为空，请先放入数据: {settings.knowledge_dir}"
        )

    store.add_documents(chunks)
    stats = {
        "raw_docs": len(raw),
        "chunks": len(chunks),
        "persist_dir": settings.chroma_dir,
    }
    logger.info("知识入库完成: {}", stats)
    return stats


if __name__ == "__main__":
    print(json.dumps(run_ingestion(), ensure_ascii=False, indent=2))
