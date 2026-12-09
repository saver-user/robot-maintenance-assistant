"""知识入库流水线：解析 → 切分 → 向量化 → Chroma 持久化。

支持 data/knowledge/ 及受控上传目录的四类来源：
- *.md / *.txt        : 手册与规程文本（按标题+段落切分，保留真实章节定位）
- *.pdf               : 原厂手册 PDF（pypdf 按真实页码逐页提取）
- fault_codes.json    : 故障码对照表（每条展开为一条文档，保留结构化字段）
- work_orders.json    : 历史工单（脱敏样例，供检索与备件查询）
- published_cases     : 经工程师审核发布的现场经验案例（草稿/撤回绝不入语料）
"""

import hashlib
import json
import re
import sqlite3
from pathlib import Path

from langchain_core.documents import Document
from loguru import logger

from src.config import settings
from src.rag.vector_store import get_vector_store

_HEADING_RE = re.compile(r"^#{1,6}\s+(.+)$")


def _stable_chunk_id(source: str, page: object, content: str, index: int) -> str:
    raw = f"{source}|{page}|{index}|{content}".encode("utf-8", errors="ignore")
    return hashlib.sha256(raw).hexdigest()[:16]


def _load_text_docs_from(directory: Path, *, synthetic: bool = True) -> list[Document]:
    """加载目录下全部 md/txt 手册文档。"""
    if not directory.is_dir():
        return []
    docs: list[Document] = []
    for pattern in ("*.md", "*.txt"):
        for fp in sorted(directory.glob(pattern)):
            if not fp.is_file():
                continue
            text = fp.read_text(encoding="utf-8")
            docs.append(
                Document(
                    page_content=text,
                    metadata={
                        "source": fp.name,
                        "page": "全文",
                        "doc_type": "manual",
                        "robot_model": "generic-six-axis",
                        "synthetic": synthetic,
                    },
                )
            )
    return docs


def _load_pdf_docs_from(directory: Path, *, synthetic: bool = False) -> list[Document]:
    """使用 pypdf 按真实页码加载 PDF 文档，绝不虚构页码。"""
    if not directory.is_dir():
        return []
    pdf_files = sorted(p for p in directory.glob("*.pdf") if p.is_file())
    if not pdf_files:
        return []
    try:
        from pypdf import PdfReader
    except ImportError:
        logger.warning("pypdf 未安装，跳过 PDF 文档解析")
        return []

    docs: list[Document] = []
    for fp in pdf_files:
        try:
            reader = PdfReader(str(fp))
            for page_idx, page in enumerate(reader.pages, 1):
                text = (page.extract_text() or "").strip()
                if not text:
                    continue
                docs.append(
                    Document(
                        page_content=text,
                        metadata={
                            "source": fp.name,
                            "page": page_idx,
                            "doc_type": "manual",
                            "robot_model": "generic-six-axis",
                            "synthetic": synthetic,
                        },
                    )
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning("PDF 解析失败 {}: {}", fp.name, exc)
    return docs


def _load_text_docs() -> list[Document]:
    """加载主知识目录的 md/txt 与 pdf 手册文档。"""
    base = Path(settings.knowledge_dir)
    return _load_text_docs_from(base, synthetic=True) + _load_pdf_docs_from(base, synthetic=False)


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
                    "page": rec["code"],
                    "doc_type": "fault_code",
                    "code": rec["code"],
                    "robot_model": rec.get("robot_model", "generic-six-axis"),
                    "synthetic": True,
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
                    "page": rec["order_id"],
                    "doc_type": "work_order",
                    "order_id": rec["order_id"],
                    "robot_model": rec.get("robot_model", "generic-six-axis"),
                    "synthetic": True,
                },
            )
        )
    return docs


def load_published_case_docs(runtime_dir: Path | None = None) -> list[Document]:
    """从工作台 SQLite 加载仅 status='published' 的已审核经验案例及受控上传文档。"""
    if runtime_dir is None:
        return []
    docs: list[Document] = []
    uploaded_dir = runtime_dir / "knowledge_docs"
    if uploaded_dir.is_dir():
        docs.extend(_load_text_docs_from(uploaded_dir, synthetic=False))
        docs.extend(_load_pdf_docs_from(uploaded_dir, synthetic=False))

    db_path = runtime_dir / "workbench.sqlite"
    if not db_path.is_file():
        return docs
    try:
        with sqlite3.connect(db_path) as db:
            db.row_factory = sqlite3.Row
            exists = db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='knowledge_cases'"
            ).fetchone()
            if not exists:
                return docs
            rows = db.execute(
                "SELECT * FROM knowledge_cases WHERE status='published' ORDER BY published_at DESC"
            ).fetchall()
            for r in rows:
                content = (
                    f"已审核经验案例 {r['id']}（机型：{r['robot_model']}，"
                    f"报警码：{r['alarm_code'] or '无'}，版本 v{r['version']}）\n"
                    f"标题：{r['title']}\n"
                    f"故障现象：{r['symptom']}\n"
                    f"确认根因：{r['actual_cause']}\n"
                    f"验证措施：{r['resolution']}\n"
                    f"关联备件：{r['spare_parts'] or '无'}"
                )
                docs.append(
                    Document(
                        page_content=content,
                        metadata={
                            "source": f"case:{r['id']}",
                            "page": f"v{r['version']}",
                            "doc_type": "published_case",
                            "case_id": r["id"],
                            "robot_model": r["robot_model"] or "generic-six-axis",
                            "controller": r["controller"] or "",
                            "synthetic": False,
                        },
                    )
                )
    except sqlite3.Error as exc:
        logger.warning("读取已发布经验案例失败: {}", exc)
    return docs


def chunk_documents(docs: list[Document]) -> list[Document]:
    """段落级切分（保留真实章节标题定位与稳定 chunk_id；短文档保持整条）。"""
    from src.config import settings as st

    chunked: list[Document] = []
    for doc in docs:
        source = str(doc.metadata.get("source", "unknown"))
        if len(doc.page_content) <= st.chunk_size:
            meta = {
                **doc.metadata,
                "chunk_id": _stable_chunk_id(source, doc.metadata.get("page"), doc.page_content, 0),
            }
            chunked.append(Document(page_content=doc.page_content, metadata=meta))
            continue

        parts = [p.strip() for p in doc.page_content.split("\n\n") if p.strip()]
        buf, buf_len = "", 0
        current_section = doc.metadata.get("page")
        buf_section = current_section
        idx = 0
        for part in parts:
            first_line = part.splitlines()[0].strip()
            heading_match = _HEADING_RE.match(first_line)
            if heading_match:
                if buf:
                    meta = {
                        **doc.metadata,
                        "page": buf_section,
                        "chunk_id": _stable_chunk_id(source, buf_section, buf, idx),
                    }
                    chunked.append(Document(page_content=buf, metadata=meta))
                    idx += 1
                    buf, buf_len = "", 0
                current_section = heading_match.group(1).strip()
                buf_section = current_section
            if buf_len + len(part) > st.chunk_size and buf:
                meta = {
                    **doc.metadata,
                    "page": buf_section,
                    "chunk_id": _stable_chunk_id(source, buf_section, buf, idx),
                }
                chunked.append(Document(page_content=buf, metadata=meta))
                idx += 1
                buf, buf_len = part, len(part)
                buf_section = current_section
            else:
                if not buf:
                    buf_section = current_section
                buf = f"{buf}\n\n{part}" if buf else part
                buf_len = len(buf)
        if buf:
            meta = {
                **doc.metadata,
                "page": buf_section,
                "chunk_id": _stable_chunk_id(source, buf_section, buf, idx),
            }
            chunked.append(Document(page_content=buf, metadata=meta))
    return chunked


def load_raw_documents(runtime_dir: Path | None = None) -> list[Document]:
    """加载全部原始文档（未切分），带完整 metadata。"""
    return (
        _load_text_docs()
        + _load_fault_code_docs()
        + _load_work_order_docs()
        + load_published_case_docs(runtime_dir)
    )


def load_knowledge_corpus(runtime_dir: Path | None = None) -> list[Document]:
    """构建统一知识语料（切分 + 完整 metadata + 稳定 chunk_id）。

    RAG 入库与 Agent 检索必须共用本函数，保证同一份文档在向量库与
    BM25 中拥有相同的 page_content 与 doc_type，否则 RRF 融合键
    无法对齐，且按 doc_type/机型过滤的工具会失效。
    """
    return chunk_documents(load_raw_documents(runtime_dir))


def run_ingestion(runtime_dir: Path | None = None) -> dict:
    """非破坏式全量入库：先完整加载并校验非空，再替换活跃集合。"""
    raw = load_raw_documents(runtime_dir)
    chunks = chunk_documents(raw)
    if not chunks:
        raise RuntimeError(
            f"知识目录为空，已保留原有索引未清空: {settings.knowledge_dir}"
        )

    store = get_vector_store()
    store.delete_collection()
    store = get_vector_store()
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
