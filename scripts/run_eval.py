"""一键评测脚本：python scripts/run_eval.py

跑通流程：加载评测集 → 逐条调用诊断图 → LLM-as-Judge 打分 → 输出报告。
报告落盘 evals/reports/，支持版本间对比（文件名含时间戳）。
"""

import json
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from langchain_core.messages import HumanMessage
from loguru import logger

from src.agent.graph import run_diagnosis
from src.evals.dataset import load_eval_set, validate_eval_set
from src.evals.judge import judge_one
from src.llm.client import get_chat_model
from src.schemas import DiagnosisRequest

REPORT_DIR = Path(__file__).resolve().parent.parent / "evals" / "reports"


def preflight() -> bool:
    """模型网关连通性预检：失败则不跑评测，避免生成全 0 分的垃圾报告。"""
    logger.info("模型网关预检中...")
    try:
        reply = get_chat_model(temperature=0.0).invoke(
            [HumanMessage(content="只回复两个字：正常")]
        )
        logger.info("网关连通: {}", str(reply.content)[:40])
        return True
    except Exception as exc:  # noqa: BLE001
        logger.error("网关不可用，评测中止: {}", str(exc)[:200])
        logger.error("请检查 .env 的 LLM_API_KEY / LLM_BASE_URL 是否为最新有效值")
        return False


def main() -> None:
    if not preflight():
        sys.exit(1)

    eval_set = load_eval_set()
    stats = validate_eval_set(eval_set)
    logger.info("评测集加载: {}", stats)

    results = []
    for item in eval_set:
        logger.info("评测 {}/{}: {} [{}]", len(results) + 1, len(eval_set),
                    item["id"], item["category"])
        try:
            outcome = run_diagnosis(
                DiagnosisRequest(fault_description=item["fault_description"])
            )
            verdict = judge_one(
                question=item["fault_description"],
                expected=item,
                actual=outcome["diagnosis"],
            )
            results.append({
                "id": item["id"],
                "category": item["category"],
                "expected_behavior": item["expected_behavior"],
                "verdict": verdict.verdict,
                "score": verdict.score,
                "reason": verdict.reason,
            })
        except Exception as exc:  # noqa: BLE001
            logger.error("样本 {} 失败: {}", item["id"], exc)
            results.append({
                "id": item["id"], "category": item["category"],
                "verdict": "error", "score": 0.0, "reason": str(exc),
            })
        time.sleep(0.5)  # 温和限速

    scores = [r["score"] for r in results]
    from src.config import settings
    summary = {
        "timestamp": datetime.now().isoformat(),
        "total": len(results),
        "avg_score": round(sum(scores) / len(scores), 4) if scores else 0,
        "pass_rate": round(sum(1 for r in results if r["verdict"] == "pass") / len(results), 4),
        "fail_ids": [r["id"] for r in results if r["verdict"] == "fail"],
        "versions": {
            "llm": settings.llm_model,
            "embedding": settings.embedding_model,
            "confidence_threshold": settings.confidence_threshold,
        },
    }

    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    report_path = REPORT_DIR / f"eval-{datetime.now():%Y%m%d-%H%M%S}.json"
    report_path.write_text(
        json.dumps({"summary": summary, "details": results}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    print("\n" + "=" * 50)
    print(f"平均分: {summary['avg_score']}  通过率: {summary['pass_rate']}")
    print(f"失败样本: {summary['fail_ids'] or '无'}")
    print(f"报告已保存: {report_path}")

    # baseline 门禁：与上一份报告对比，下降超阈值则失败退出（CI 可用）
    previous = _load_previous_report(report_path)
    if previous:
        prev_avg = previous.get("summary", {}).get("avg_score", 0)
        delta = round(summary["avg_score"] - prev_avg, 4)
        print(f"对比上一版平均分: {prev_avg} → {summary['avg_score']} (Δ{delta:+.4f})")
        if delta < -0.10:
            logger.error("评测退化门禁触发: 平均分下降超过 0.10")
            sys.exit(1)


def _load_previous_report(current_path: Path) -> dict | None:
    """读取本次报告之前的最后一份报告。"""
    reports = sorted(
        (p for p in REPORT_DIR.glob("eval-*.json") if p != current_path),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    if not reports:
        return None
    try:
        return json.loads(reports[0].read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None


if __name__ == "__main__":
    main()
