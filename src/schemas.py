"""数据契约（PRD FR-05）：结构化输入输出 + 引用溯源 + 置信度 + 转人工标记。"""

from pydantic import BaseModel, Field


class DiagnosisRequest(BaseModel):
    """诊断请求。"""

    fault_description: str = Field(
        description="故障现象描述", min_length=1
    )
    robot_model: str = Field(
        default="generic-six-axis", description="设备机型（本期锁定六轴关节机器人）"
    )


class Evidence(BaseModel):
    """引用证据（PRD FR-06：每条结论必须可溯源）。"""

    quote: str = Field(description="原文片段")
    source_doc: str = Field(description="来源文档名")
    page: int | str | None = Field(
        default=None, description="页码或章节号（如 3 或 '第4节 备件储备建议'）"
    )


class DiagnosisResult(BaseModel):
    """诊断结果。LLM 结构化输出的唯一契约。"""

    fault_type: str = Field(description="故障类型：机械/电气/控制/传感器/其他")
    possible_causes: list[str] = Field(description="按可能性排序的可能原因（3-5个）")
    confidence: float = Field(ge=0.0, le=1.0, description="诊断置信度 0-1")
    repair_steps: list[str] = Field(description="维修步骤（按顺序执行）")
    evidence: list[Evidence] = Field(description="引用证据列表，无可靠来源时必须为空并明示")
    need_human: bool = Field(default=False, description="是否建议转人工工程师")
    notes: str = Field(default="", description="补充说明（如多源冲突、资料不足提示）")


class JudgeVerdict(BaseModel):
    """LLM-as-Judge 评审结论（评测层）。"""

    verdict: str = Field(description="pass / partial / fail")
    score: float = Field(ge=0.0, le=1.0, description="得分 0-1")
    reason: str = Field(description="判定理由，必须指向具体差异点")
