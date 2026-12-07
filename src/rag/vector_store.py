"""Chroma 向量库封装（本地持久化）。"""

from langchain_chroma import Chroma

from src.config import settings
from src.llm.client import get_embeddings


def get_vector_store() -> Chroma:
    """获取持久化向量库实例。embedding 模型变更需重建索引。"""
    return Chroma(
        collection_name="robot_kb",
        embedding_function=get_embeddings(),
        persist_directory=settings.chroma_dir,
    )
