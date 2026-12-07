"""评测集管理（PRD FR-09）：加载与分布校验。

评测集必须覆盖五类样本：common（常见）/ missing_field（缺字段）
/ conflict（多源冲突）/ out_of_scope（超范围应拒答）/ long_tail（长尾）。
"""

import json
from pathlib import Path

from src.config import settings

REQUIRED_CATEGORIES = {"common", "missing_field", "conflict", "out_of_scope", "long_tail"}


def load_eval_set() -> list[dict]:
    """加载评测集并校验类别覆盖。"""
    fp = Path(settings.eval_set_path)
    if not fp.exists():
        raise FileNotFoundError(f"评测集不存在: {fp}")
    data = json.loads(fp.read_text(encoding="utf-8"))
    categories = {item["category"] for item in data}
    missing = REQUIRED_CATEGORIES - categories
    if missing:
        raise ValueError(f"评测集缺少类别: {missing}")
    return data


def validate_eval_set(data: list[dict]) -> dict:
    """校验每条样本字段完整，返回统计。"""
    required_fields = {"id", "category", "fault_description", "expected_behavior"}
    issues = [
        item.get("id", "unknown")
        for item in data
        if not required_fields.issubset(item.keys())
    ]
    if issues:
        raise ValueError(f"样本缺少必填字段: {issues}")
    by_cat: dict[str, int] = {}
    for item in data:
        by_cat[item["category"]] = by_cat.get(item["category"], 0) + 1
    return {"total": len(data), "by_category": by_cat}
