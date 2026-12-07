"""诊断反馈落盘（PRD FR-08）：字段级反馈 + 版本关联，支持案例沉淀与可复现。"""

import json
from datetime import datetime
from pathlib import Path

from src.config import settings

FEEDBACK_PATH = Path(settings.feedback_path)


def save_feedback(
    *,
    fault_description: str,
    diagnosis: dict,
    actual_cause: str,
    adopted: str,
    note: str = "",
) -> dict:
    """写入一条反馈记录（JSONL 追加，不覆盖历史）。"""
    record = {
        "time": datetime.now().isoformat(timespec="seconds"),
        "fault_description": fault_description,
        "fault_type": diagnosis.get("fault_type"),
        "confidence": diagnosis.get("confidence"),
        "possible_causes": diagnosis.get("possible_causes", []),
        "need_human": diagnosis.get("need_human"),
        "actual_cause": actual_cause,
        "adopted": adopted,
        "note": note,
        "version": {
            "llm": settings.llm_model,
            "embedding": settings.embedding_model,
            "confidence_threshold": settings.confidence_threshold,
        },
    }
    FEEDBACK_PATH.parent.mkdir(parents=True, exist_ok=True)
    with FEEDBACK_PATH.open("a", encoding="utf-8") as fp:
        fp.write(json.dumps(record, ensure_ascii=False) + "\n")
    return record


def load_feedback(limit: int = 50) -> list[dict]:
    """读取最近 N 条反馈（坏行跳过，不阻塞）。"""
    if not FEEDBACK_PATH.exists():
        return []
    lines = FEEDBACK_PATH.read_text(encoding="utf-8").splitlines()[-limit:]
    records: list[dict] = []
    for line in lines:
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return records
