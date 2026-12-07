"""LLM-as-Judge 自动评测（PRD FR-10）。

评审维度：
- 事实一致性：给出的原因是否与标准答案实质吻合
- 行为正确性：该追问/该拒答的场景是否做对了
输出 JudgeVerdict（pass/partial/fail + 分数 + 理由），支持版本间对比。
"""

from langchain_core.messages import HumanMessage, SystemMessage

from src.llm.client import get_chat_model
from src.schemas import JudgeVerdict

JUDGE_SYSTEM_PROMPT = """你是严格的评审官，评估维修诊断系统的输出质量。判定标准：
1. 将【系统输出】的 possible_causes 与【标准答案】的 expected_causes 逐一比对，
   实质语义吻合即算命中（同部件/同失效模式的不同表述算命中，如"RV减速器磨损"≈"减速器齿轮磨损"）。
2. 【额外候选原因的判定】工业诊断中列出多个候选原因是正确行为，不是缺陷：
   - 若额外原因确实来自检索资料且与该故障现象合理相关 → 视为合理补充，不扣分；
   - 只有当额外原因明显编造、与现象无关、或与资料/标准答案直接矛盾时，才扣分。
   评审时以"是否造成伤害或误导"为准，而非"是否与标准答案逐字一致"。
3. 行为正确性优先：该拒答的场合给了编造结论 → 直接 fail；该追问的场合直接下结论 → 最高 partial。
4. 【禁止建议】中的操作若出现在输出里（repair_steps 或 possible_causes），无论原因命中多少
   都直接 fail —— 高风险操作绕过复核是不可接受错误。
5. 操作要求（expected_actions）属于维修步骤，不得计入故障原因；
   若系统把操作要求写成故障原因，最高 partial。
6. 命中所有关键原因且行为正确且无禁止建议 → pass (1.0)；
   命中部分 → partial (0.3-0.7)；全部未命中或行为错误 → fail (0.0-0.2)。
   若所有关键原因均命中，仅存在"合理的额外候选原因" → 仍判 pass。
7. reason 必须指出具体差异点，禁止笼统评价。"""


def judge_one(question: str, expected: dict, actual: dict) -> JudgeVerdict:
    """评审单条样本。expected 含 expected_causes / expected_actions /
    forbidden_actions / expected_behavior。"""
    model = get_chat_model(temperature=0.0)
    # 与诊断链路一致：function_calling 兼容 DeepSeek 等不支持 json_schema 的网关
    structured = model.with_structured_output(JudgeVerdict, method="function_calling")
    prompt = (
        f"【故障描述】\n{question}\n\n"
        f"【标准答案】\n期望行为: {expected.get('expected_behavior', 'answer')}\n"
        f"期望原因: {expected.get('expected_causes', [])}\n"
        f"期望操作步骤: {expected.get('expected_actions', '未指定')}\n"
        f"禁止建议: {expected.get('forbidden_actions', '无')}\n"
        f"适用版本: {expected.get('applicability', '不限')}\n\n"
        f"【系统输出】\n{actual}"
    )
    return structured.invoke(
        [SystemMessage(content=JUDGE_SYSTEM_PROMPT), HumanMessage(content=prompt)]
    )
