"""统一启动入口（默认打开统一多模态工作台）。

用法:
    python main.py           # 统一工作台 http://127.0.0.1:8765
    python main.py workbench # 同上，本地融合无需模型密钥
    python main.py ui        # Streamlit 文本诊断/样例演示 http://127.0.0.1:8501
    python main.py api       # 文本诊断 API http://127.0.0.1:8000/docs
    python main.py mcp       # 标准 MCP Server（stdio JSON-RPC 2.0，供外部 AI 客户端接入）
    python main.py check     # 离线环境与能力检查，不调用模型
    python main.py ingest    # 向量入库（需要 Embedding 配置）
    python main.py eval      # 调用已配置模型评测
    python main.py workbench --host 0.0.0.0 --port 8765
"""

import argparse
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from src.config import model_capabilities, settings  # noqa: E402


def check() -> int:
    """检查基础依赖；模型为独立可选能力，不因缺少 .env 阻止本地演示。"""
    problems: list[str] = []
    print("=" * 52)
    print("  工业机器人维修诊断助手 · 环境自检")
    print("=" * 52)
    print(f"Python : {sys.version.split()[0]}")
    print(f"解释器 : {sys.executable}")
    if sys.version_info < (3, 11):
        problems.append("Python 版本过低，需要 >= 3.11")

    try:
        from importlib.metadata import version

        import langchain  # noqa: F401
        import langchain_core  # noqa: F401
        import langgraph  # noqa: F401

        print(f"依赖   : langchain {version('langchain')} / "
              f"core {version('langchain-core')} / langgraph {version('langgraph')}")
    except Exception as exc:  # noqa: BLE001
        problems.append(f"依赖缺失或损坏: {exc}")

    capabilities = model_capabilities()
    print("本地融合: 可用（无需模型密钥）")
    print("文本模型: " + ("已配置（未检测网络）" if capabilities["text_model"] else
                         "未配置，可使用本地工作台/样例演示"))
    print("原图理解: " + ("已配置（未检测网络）" if capabilities["vision_model"] else "未配置"))
    print("检索模式: " + ("向量 + BM25（向量失败时降级）" if capabilities["embedding"] else
                         "BM25（Embedding 未配置，不影响文本诊断）"))
    if not (ROOT / ".env").exists():
        print("配置文件: 无 .env；也可通过环境变量配置模型")

    knowledge_dir = Path(settings.knowledge_dir)
    n_files = len([p for p in knowledge_dir.glob("*") if p.is_file()])
    print(f"知识库 : {n_files} 个文件")
    if n_files == 0:
        problems.append("知识目录为空，请添加样例或授权资料")

    chroma_dir = Path(settings.chroma_dir)
    has_index = chroma_dir.exists() and any(chroma_dir.iterdir())
    print(f"向量库 : {'存在本地文件' if has_index else '未建立'}（BM25 无需向量索引）")
    eval_set = Path(settings.eval_set_path)
    print(f"评测集 : {'存在' if eval_set.exists() else '缺失（不影响工作台启动）'}")
    print("-" * 52)
    if problems:
        print("待处理：")
        for problem in problems:
            print(f"  - {problem}")
        return 1
    print("基础环境就绪；可选模型能力见上方状态。")
    return 0


def run_ui(host: str = "127.0.0.1", port: int = 8501) -> None:
    app = ROOT / "ui" / "app.py"
    print(f"启动 Streamlit 演示界面: http://{host}:{port}")
    result = subprocess.run(
        [sys.executable, "-m", "streamlit", "run", str(app),
         "--server.address", host, "--server.port", str(port)],
        check=False,
        cwd=str(ROOT),
    )
    if result.returncode:
        sys.exit(result.returncode)


def run_api(host: str = "127.0.0.1", port: int = 8000) -> None:
    import uvicorn

    print(f"启动 FastAPI: http://{host}:{port}/docs")
    uvicorn.run("src.api.main:app", host=host, port=port, reload=False)


def run_workbench(host: str = "127.0.0.1", port: int = 8765) -> None:
    import uvicorn

    print(f"Robot Care Workbench: http://{host}:{port}")
    uvicorn.run("src.workbench.app:app", host=host, port=port)


def run_ingest() -> None:
    from src.config import embedding_ready

    if not embedding_ready():
        sys.exit("向量入库需要完整 Embedding 配置；本地 BM25 检索无需执行入库。")
    from src.rag.ingestion import run_ingestion

    stats = run_ingestion()
    print(f"入库完成: 原始 {stats['raw_docs']} 条 → 切分 {stats['chunks']} 条")
    print(f"持久化: {stats['persist_dir']}")


def run_eval() -> None:
    script = ROOT / "scripts" / "run_eval.py"
    result = subprocess.run([sys.executable, str(script)], check=False, cwd=str(ROOT))
    if result.returncode:
        sys.exit(result.returncode)


def run_mcp() -> None:
    from src.mcp.server import serve_stdio

    serve_stdio()


def server_port(value: str) -> int:
    try:
        port = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("端口必须是 1–65535 的整数") from exc
    if not 1 <= port <= 65535:
        raise argparse.ArgumentTypeError("端口必须在 1–65535 之间")
    return port


def main() -> None:
    parser = argparse.ArgumentParser(
        description="工业机器人维修诊断助手 · 统一启动入口",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument(
        "action", nargs="?", default="workbench",
        choices=["ui", "api", "ingest", "eval", "check", "workbench", "mcp"],
        help="默认 workbench；mcp 为标准 stdio MCP 服务；ui 为 Streamlit 演示",
    )
    parser.add_argument("--host", default=os.environ.get("WORKBENCH_HOST") or "127.0.0.1",
                        help="监听地址；本机默认 127.0.0.1，容器使用 0.0.0.0")
    parser.add_argument("--port", type=server_port, help="服务端口；覆盖 WORKBENCH_PORT")
    args = parser.parse_args()
    if not args.host.strip():
        parser.error("监听地址不能为空")
    port = args.port
    if port is None and os.environ.get("WORKBENCH_PORT"):
        try:
            port = server_port(os.environ["WORKBENCH_PORT"])
        except argparse.ArgumentTypeError as exc:
            parser.error(str(exc))

    if args.action == "check":
        sys.exit(check())
    elif args.action == "ui":
        if check() != 0:
            sys.exit(1)
        run_ui(args.host, port or 8501)
    elif args.action == "workbench":
        run_workbench(args.host, port or 8765)
    elif args.action == "api":
        run_api(args.host, port or 8000)
    elif args.action == "ingest":
        run_ingest()
    elif args.action == "eval":
        run_eval()
    elif args.action == "mcp":
        run_mcp()


if __name__ == "__main__":
    main()
