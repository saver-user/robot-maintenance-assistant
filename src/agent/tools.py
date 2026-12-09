"""Agent 工具层（PRD FR-04）：手册检索 / 故障码查询 / 历史工单 / 备件查询。

四个工具均为 LangChain Tool，可被 bind_tools 调用（ReAct 升级路径），
当前由诊断图的 gather_evidence 节点显式调用并记录轨迹。
"""

import json
from pathlib import Path

from langchain_core.tools import tool

from src.config import settings
from src.rag.ingestion import load_knowledge_corpus
from src.rag.retriever import HybridRetriever

# 模块级单例：BM25 索引在首次调用时惰性构建
_retriever: HybridRetriever | None = None


def reset_retriever_cache() -> None:
    """案例发布/撤回或文档上传后刷新内存检索缓存。"""
    global _retriever
    _retriever = None


def _get_retriever_with_corpus() -> HybridRetriever:
    """构建带 BM25 语料的检索器。

    复用入库流水线 load_knowledge_corpus()，使 BM25 语料与向量库共用
    相同的切分粒度和完整 metadata（含 doc_type），确保 RRF 对齐、
    按 doc_type 过滤的工具可用。
    """
    global _retriever
    if _retriever is None:
        _retriever = HybridRetriever(corpus=load_knowledge_corpus())
    return _retriever


@tool
def search_manual(query: str) -> str:
    """检索设备手册与知识库，返回最相关的资料片段。用于查询维护规程、故障处理流程。"""
    docs = _get_retriever_with_corpus().retrieve(query)
    if not docs:
        return "（知识库中未检索到相关资料）"
    return "\n\n---\n\n".join(
        f"[资料{i + 1} | 来源: {d.metadata.get('source', 'unknown')}]\n{d.page_content}"
        for i, d in enumerate(docs)
    )


@tool
def query_fault_code(code: str) -> str:
    """按故障码精确查询对照表，返回现象、可能原因与处理措施。输入形如 E1001。"""
    fp = Path(settings.knowledge_dir) / "fault_codes.json"
    if not fp.exists():
        return "（故障码对照表未加载）"
    records = json.loads(fp.read_text(encoding="utf-8"))
    for rec in records:
        if rec["code"].upper() == code.strip().upper():
            return json.dumps(rec, ensure_ascii=False)
    return f"（未找到故障码 {code}，可能是非标准码或知识库未覆盖）"


@tool
def query_work_orders(fault_description: str) -> str:
    """检索相似历史工单，返回实际原因与处理措施，辅助经验复用。"""
    docs = _get_retriever_with_corpus().retrieve(fault_description)
    orders = [d for d in docs if "work_order" in d.metadata.get("doc_type", "")]
    if not orders:
        return "（无相似历史工单）"
    return "\n\n".join(d.page_content for d in orders[:3])


@tool
def query_spare_parts(fault_type: str) -> str:
    """按故障类型查询历史上更换过的备件清单，辅助备件准备。fault_type: 机械/电气/控制/传感器。"""
    fp = Path(settings.knowledge_dir) / "work_orders.json"
    if not fp.exists():
        return "（工单数据未加载）"
    records = json.loads(fp.read_text(encoding="utf-8"))
    matched = [r for r in records if fault_type in r.get("category", "")]
    parts = {p for r in matched for p in r.get("spare_parts", [])}
    return "、".join(sorted(parts)) if parts else f"（暂无 {fault_type} 类工单的备件记录）"


ALL_TOOLS = [search_manual, query_fault_code, query_work_orders, query_spare_parts]
