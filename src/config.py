"""全局配置：从 .env 读取，模型网关可插拔（OpenAI 兼容协议）。"""

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    """应用配置。所有密钥仅从环境变量注入，绝不硬编码。"""

    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    workbench_env: str = "development"
    workbench_auth_enabled: bool = False

    # --- 对话模型（OpenAI 兼容：DeepSeek / Qwen / 智谱 / OpenAI）---
    llm_base_url: str = "https://api.deepseek.com/v1"
    llm_api_key: str = ""
    llm_model: str = "deepseek-chat"
    llm_timeout: float = 90.0

    # --- 可选原图理解；仅用户明确启用时发送原图 ---
    vision_base_url: str = ""
    vision_api_key: str = ""
    vision_model: str = ""
    vision_timeout: float = 60.0

    # --- Embedding 模型（独立配置，默认 DashScope 兼容接口）---
    embedding_base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    embedding_api_key: str = ""
    embedding_model: str = "text-embedding-v3"

    # --- 诊断参数（PRD FR-07，实测后校准）---
    confidence_threshold: float = 0.6

    # --- 检索参数 ---
    top_k: int = 5
    chunk_size: int = 500
    chunk_overlap: int = 50

    # --- 路径 ---
    chroma_dir: str = str(BASE_DIR / "data" / "chroma")
    knowledge_dir: str = str(BASE_DIR / "data" / "knowledge")
    eval_set_path: str = str(BASE_DIR / "evals" / "eval_set.json")
    feedback_path: str = str(BASE_DIR / "data" / "feedback.jsonl")


settings = Settings()


def is_key_ready(key: str) -> bool:
    """判断密钥是否真实可用：非空且非占位符。

    UI 与启动自检共用此函数，避免两处判断口径不一致
    （空字符串曾被 UI 误判为"在线诊断"）。
    """
    key = (key or "").strip()
    return bool(key) and not key.startswith("sk-xxxx")


def diagnosis_ready() -> bool:
    """文本模型配置完整；不依赖 Embedding，不代表已通过网络连通验证。"""
    return bool(
        is_key_ready(settings.llm_api_key)
        and settings.llm_base_url.strip()
        and settings.llm_model.strip()
    )


def embedding_ready() -> bool:
    """向量检索/入库的独立配置状态。"""
    return bool(
        is_key_ready(settings.embedding_api_key)
        and settings.embedding_base_url.strip()
        and settings.embedding_model.strip()
    )


def vision_ready() -> bool:
    """原图理解的独立配置状态，与本地 YOLO 无关。"""
    return bool(
        is_key_ready(settings.vision_api_key)
        and settings.vision_base_url.strip()
        and settings.vision_model.strip()
    )


def model_capabilities() -> dict[str, bool]:
    """所有界面共用配置口径；只返回布尔值，不暴露密钥和网关。"""
    return {
        "text_model": diagnosis_ready(),
        "embedding": embedding_ready(),
        "vision_model": vision_ready(),
        "local": True,
    }


def keys_ready() -> bool:
    """兼容旧调用：完整文本+向量配置；诊断入口请使用 diagnosis_ready。"""
    return diagnosis_ready() and embedding_ready()
