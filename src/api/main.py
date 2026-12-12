"""FastAPI 服务入口（PRD FR-11 后端）。

启动: .venv/Scripts/python.exe -m uvicorn src.api.main:app --reload --port 8000
"""

import logging

from fastapi import FastAPI, HTTPException

from src.agent.graph import run_diagnosis
from src.config import diagnosis_ready
from src.schemas import DiagnosisRequest

logger = logging.getLogger(__name__)

app = FastAPI(
    title="工业机器人维修诊断助手",
    description=(
        "robot-maintenance-assistant · RAG + LangGraph Agent + "
        "Structured Output + Evaluation"
    ),
    version="0.8.0",
)


@app.get("/api/health")
def health() -> dict:
    """健康检查。"""
    return {"status": "ok", "service": "robot-maintenance-assistant", "version": "0.8.0"}


@app.post("/api/diagnose")
def diagnose(request: DiagnosisRequest) -> dict:
    """执行一次完整诊断：取证 → 结构化诊断 → 置信度路由 → 定稿/转人工。"""
    if not diagnosis_ready():
        raise HTTPException(status_code=503, detail="尚未配置文本诊断模型，可先使用本地统一工作台")
    try:
        return run_diagnosis(request)
    except Exception as exc:  # noqa: BLE001
        logger.exception("Diagnosis failed")
        raise HTTPException(
            status_code=502, detail="诊断服务暂不可用，请稍后重试或检查本地日志"
        ) from exc
