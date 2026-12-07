"""一键入库脚本：python scripts/ingest.py"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.rag.ingestion import run_ingestion

if __name__ == "__main__":
    stats = run_ingestion()
    print(f"入库完成: 原始文档 {stats['raw_docs']} 条 → 切分 {stats['chunks']} 条")
    print(f"持久化目录: {stats['persist_dir']}")
