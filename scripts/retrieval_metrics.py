"""离线检索指标（CI 可跑，无需 LLM key）。

计算评测集在 BM25/混合检索下的 recall@k 与 MRR@k，
输出 JSON 报告并支持 baseline 门禁（下降超阈值退出码 1）。

用法: python scripts/retrieval_metrics.py
"""

import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.agent.tools import _get_retriever_with_corpus  # noqa: E402
from src.evals.dataset import load_eval_set  # noqa: E402

REPORT_DIR = ROOT / "evals" / "reports"
K = 5
ABSTENTION_CATEGORIES = frozenset({"missing_field", "out_of_scope"})


def _expected_keywords(item: dict) -> list[str]:
    """从评测样本中提取期望原因的关键词（取前 4 字作为命中锚点）。"""
    keywords = []
    for cause in item.get("expected_causes", []):
        clean = "".join(c for c in cause if "\u4e00" <= c <= "\u9fff" or c.isalnum())
        if len(clean) >= 4:
            keywords.append(clean[:4])
    return keywords


def compute_metrics() -> dict:
    eval_set = load_eval_set()
    retriever = _get_retriever_with_corpus()

    recalls: list[float] = []
    reciprocal_ranks: list[float] = []
    retrievable_recalls: list[float] = []
    by_category: dict[str, list[float]] = {}
    details = []

    for item in eval_set:
        query = item["fault_description"]
        retrieved = retriever.retrieve(query, k=K)
        texts = [d.page_content for d in retrieved]
        keywords = _expected_keywords(item)

        hits = []
        for idx, text in enumerate(texts, 1):
            for kw in keywords:
                if kw in text and kw not in hits:
                    hits.append(kw)
                    reciprocal_ranks.append(1.0 / idx)

        recall = len(hits) / len(keywords) if keywords else 1.0
        recalls.append(recall)
        cat = item["category"]
        by_category.setdefault(cat, []).append(recall)
        if cat not in ABSTENTION_CATEGORIES:
            retrievable_recalls.append(recall)

        details.append({
            "id": item["id"],
            "category": cat,
            "recall": round(recall, 3),
            "hits": hits,
            "expected_keywords": keywords,
        })

    category_summary = {
        cat: {
            "count": len(vals),
            "recall@k": round(sum(vals) / len(vals), 4) if vals else 0,
        }
        for cat, vals in sorted(by_category.items())
    }

    return {
        "timestamp": datetime.now().isoformat(),
        "k": K,
        "total": len(eval_set),
        "retrievable_total": len(retrievable_recalls),
        "recall@k": round(sum(recalls) / len(recalls), 4) if recalls else 0,
        "retrievable_recall@k": (
            round(sum(retrievable_recalls) / len(retrievable_recalls), 4)
            if retrievable_recalls
            else 0
        ),
        "mrr@k": round(sum(reciprocal_ranks) / len(reciprocal_ranks), 4) if reciprocal_ranks else 0,
        "by_category": category_summary,
        "details": details,
    }


def main() -> None:
    metrics = compute_metrics()
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    path = REPORT_DIR / f"retrieval-{datetime.now():%Y%m%d-%H%M%S}.json"
    path.write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")

    print(
        f"检索指标 (k={metrics['k']}): recall@{metrics['k']}={metrics['recall@k']}  "
        f"retrievable_recall@{metrics['k']}={metrics['retrievable_recall@k']} "
        f"({metrics['retrievable_total']}/{metrics['total']})  "
        f"MRR={metrics['mrr@k']}"
    )
    print(f"报告: {path}")

    reports = sorted(
        (p for p in REPORT_DIR.glob("retrieval-*.json") if p != path),
        key=lambda p: p.stat().st_mtime, reverse=True,
    )
    if reports:
        try:
            prev = json.loads(reports[0].read_text(encoding="utf-8"))
            delta = metrics["recall@k"] - prev.get("recall@k", 0)
            print(
                f"对比上一版 recall@{metrics['k']}: "
                f"{prev.get('recall@k')} → {metrics['recall@k']} (Δ{delta:+.4f})"
            )
            if delta < -0.10:
                print("ERROR: 检索退化门禁触发，recall 下降超过 0.10")
                sys.exit(1)
        except (json.JSONDecodeError, OSError):
            pass


if __name__ == "__main__":
    main()
