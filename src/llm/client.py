"""统一模型网关：所有模型调用收敛到这一个文件（换模型只改 .env）。"""

from langchain_openai import ChatOpenAI, OpenAIEmbeddings

from src.config import settings


def get_chat_model(
    temperature: float = 0.1, *, timeout: float | None = None, max_retries: int = 2
) -> ChatOpenAI:
    """对话模型。低温度保证诊断输出稳定。空 key 用占位符避免构造崩溃（真实调用会 401）。"""
    effective_timeout = settings.llm_timeout if timeout is None else timeout
    return ChatOpenAI(
        base_url=settings.llm_base_url,
        api_key=settings.llm_api_key or "sk-placeholder-not-set",
        model=settings.llm_model,
        temperature=temperature,
        timeout=effective_timeout,
        max_retries=max_retries,
    )


def get_embeddings() -> OpenAIEmbeddings:
    """Embedding 模型（与对话模型独立配置）。"""
    return OpenAIEmbeddings(
        base_url=settings.embedding_base_url,
        api_key=settings.embedding_api_key or "sk-placeholder-not-set",
        model=settings.embedding_model,
        timeout=30,
        max_retries=2,
    )


def get_vision_model() -> ChatOpenAI:
    """Explicitly configured image-capable endpoint, independent of the text model."""
    from src.config import vision_ready

    if not vision_ready():
        raise ValueError("原图理解模型尚未配置")
    return ChatOpenAI(
        base_url=settings.vision_base_url,
        api_key=settings.vision_api_key,
        model=settings.vision_model,
        temperature=0.1,
        timeout=settings.vision_timeout,
        max_retries=1,
    )
