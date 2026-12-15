> **v0.8.0 开源迭代版** · **简体中文** · [English](README_EN.md) · [更新日志 CHANGELOG](CHANGELOG.md)
>
> 在 v0.7 企业试点底座（实名鉴权、四角色 RBAC、双人审批、哈希链审计、LOTO 工单、知识审核、TPM/备件、YOLO 标注导出）之上，v0.8.0 新增三大核心升级：**标准 MCP Server**（`python main.py mcp`）、**工业视觉异常检测引擎**（PatchCore + ORB/SSIM 基线热力图 + Farneback 光流 + 视频/VLM 机械故障分析）与 **人脸识别写操作权限门禁**，同时优化工业 RAG 检索（离线 **MRR@5 0.7939 → 0.9430**）。全量 **141 项 Python 测试 + 20 项 Playwright 浏览器 E2E 测试** 离线全绿。
>
> **边界声明**：当前仍为离线可演示/企业试点候选版，设备台账与知识库均为脱敏合成示例，PLC 为软件仿真孪生体（无实机写入），尚未完成企业实机验收。开源许可 `AGPL-3.0-only`，模型权重与现场数据不随源码发布。

# 工业机器人维修诊断助手（robot-maintenance-assistant）

[![CI](https://github.com/saver-user/robot-maintenance-assistant/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/saver-user/robot-maintenance-assistant/actions/workflows/ci.yml)
![Pytest](https://img.shields.io/badge/pytest-141%20passed-2ea44f)
![Playwright E2E](https://img.shields.io/badge/Playwright%20E2E-20%20passed-2ea44f)
![RAG MRR@5](https://img.shields.io/badge/RAG%20MRR%405-0.9430%20(%2B18.8%25)-1d4ed8)
![LLM-as-Judge](https://img.shields.io/badge/LLM--as--Judge-0.9650%20%7C%200%20Hard%20Fail-0f766e)
![MCP Server](https://img.shields.io/badge/MCP%20Server-stdio%20JSON--RPC%202.0-334155)

> 工业循证 RAG + LangGraph 智能体 + 多模态维修工作台 + 工业视觉异常检测 + 标准 MCP Server + LLM-as-Judge 评测闭环

## 界面预览（Workbench Showcase）

| 统一多模态诊断工作台（LangGraph 循证融合） | 现场视觉取证（YOLO11n / PatchCore / 热力图） |
| :---: | :---: |
| ![统一多模态诊断工作台](docs/images/multimodal-agent.png) | ![现场视觉取证](docs/images/visual-evidence.png) |

<details open>
<summary><b>点击展开 / 收起：PLC 智能体仿真诊断、回读验证与可回滚修复工作台</b></summary>

![PLC 智能体仿真与回滚](docs/images/plc-twin-repair.png)

</details>

---

## 一、核心能力全景（v0.8.0）

| 能力域 | 核心实现 | 离线可用 |
|---|---|---|
| **标准 MCP Server**（v0.8 新增） | `python main.py mcp`（JSON-RPC 2.0 stdio，7 个只读/仿真诊断工具 + 3 类资源 + 2 套提示词），支持 Claude Desktop / Cursor / Antigravity 直接接入 | 是 |
| **工业视觉异常检测**（v0.8 新增） | `src/workbench/industrial_anomaly.py` + `vision.py`：PatchCore（缓存 ResNet18 / 离线 OpenCV 多尺度纹理降级）+ ORB/SSIM 基线对齐与异常热力图 + Farneback 光流 + 实时帧/视频关键帧分析 + 可选 VLM 结构化机械缺陷识别 + YOLO 标注与数据集导出 | 是（VLM 可选） |
| **人脸识别写权限门禁**（v0.8 新增） | `src/workbench/face_auth.py` + `frontend/face-auth.js`：OpenCV 清晰度/人脸预检 + VLM/离线身份核验、定时通行会话、一键锁定与独立刷脸审计日志 | 是 |
| **统一多模态工作台** | `src/agent/multimodal/workflow.py` + `frontend/`（74 个 API 路径 / 84 个接口操作）：影像取证 + 8 情景 PLC 仿真 + 现场观察 + RAG 知识融合、证据冲突拦截、人工确认修复、回读验证与回滚 | 是 |
| **工业循证 RAG + LangGraph** | 工业标识符分词（3× 加权故障码/工单/轴号）+ RRF 精确故障码提升 + P0-1 引用校验（越界剥离）+ P0-2 证据门（无证据强制转人工） | 是（BM25 兜底） |
| **企业治理与业务域** | 四角色 RBAC、双人审批、哈希链审计、离线备份恢复、设备台账与 LOTO 工单生命周期、知识案例审核发布、TPM 预防性维护与备件库存 | 是 |

详细专题文档：
- [企业试点部署与验收](docs/企业试点部署与验收.md)
- [统一多模态智能体实现与体验](docs/统一多模态智能体-实现与体验.md)
- [工作台使用说明](docs/工作台使用说明.md)
- [PLC 智能体仿真使用与企业接入](docs/PLC智能体-仿真使用与企业接入.md)
- [GitHub 同类项目对标与改进路线](docs/GitHub同类项目对标与改进路线.md)

---

## 二、快速开始

> Python 要求 **3.11+**（`langchain-core >= 1.8` 要求），本地研发环境基于 **Python 3.12** 验证。

### 1. 本地源码启动（零密钥即可体验全量离线功能）

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate   |   Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt

python main.py check      # 离线环境与模型能力自检
python main.py workbench  # 启动统一多模态工作台 -> http://127.0.0.1:8765
```

Windows 用户也可直接双击根目录的 `启动维修工作台.cmd`。

### 2. 统一入口 `main.py` 全部模式

```bash
python main.py              # 默认：统一多模态工作台 http://127.0.0.1:8765
python main.py workbench    # 同上，支持 --host 0.0.0.0 --port 8765
python main.py mcp          # 标准 stdio MCP Server（供外部 AI 客户端接入）
python main.py api          # FastAPI 文本诊断服务 http://127.0.0.1:8000/docs
python main.py ui           # Streamlit 文本诊断与零依赖演示界面 http://127.0.0.1:8501
python main.py check        # 离线自检（Python/依赖/独立模型能力/数据/索引）
python main.py ingest       # 向量入库（仅配置 Embedding 时需要；BM25 无需入库）
python main.py eval         # 运行 30 例 LLM-as-Judge 评测并输出报告
```

### 3. 作为标准 MCP Server 接入外部 AI 客户端

在 Claude Desktop、Cursor、Antigravity 或 VS Code 的 MCP 配置中加入：

```json
{
  "mcpServers": {
    "robot-maintenance-assistant": {
      "command": "C:/Users/Windows/Desktop/robot-maintenance-assistant/.venv/Scripts/python.exe",
      "args": ["C:/Users/Windows/Desktop/robot-maintenance-assistant/main.py", "mcp"]
    }
  }
}
```

暴露能力（全部为只读或仿真模式，不向真实物理设备写入）：
- **7 个工具**：`lookup_fault_code`、`search_maintenance_manual`、`query_work_orders`、`diagnose_robot_fault`（默认离线证据门控初诊，`use_llm=true` 且已配置密钥时自动升级为完整 LangGraph 诊断）、`inspect_plc_scenario`、`list_workbench_records`、`check_system_health`
- **3 类资源**：`maintenance://knowledge/fault-codes`、`maintenance://plc/scenarios`、`maintenance://system/capabilities`
- **2 套提示词**：`robot_fault_triage`（循证故障分诊）、`shift_handover_brief`（LOTO 班次交接摘要）

### 4. 按需配置外部模型（`.env`）

本地融合、PLC 仿真、PatchCore/ORB-SSIM 异常检测、工作台与 BM25 检索无需任何 API Key。需要在线模型增强时，复制 `.env.example` 为 `.env` 后按需填写：

- **文本诊断增强**：`LLM_BASE_URL`、`LLM_MODEL`、`LLM_API_KEY`（OpenAI 兼容协议，支持 DeepSeek / Qwen / 智谱 / Claude 中转）
- **向量混合检索**：独立配置 `EMBEDDING_*` 后运行 `python main.py ingest`；未配置或失败时自动降级 BM25
- **原图 / VLM 理解**：独立配置 `VISION_*`，并在页面显式勾选后才发送原图

### 5. Docker 一键部署

```bash
docker compose up --build -d
# 访问 http://127.0.0.1:8765（默认仅绑定本机回环地址）
```

---

## 三、系统架构与目录结构

```text
故障现象 / 摄像头与视频 / PLC 仿真 / 外部 MCP 客户端
    │
    ├──► 统一多模态工作台（src/workbench/ + frontend/）
    │      ├─ 多模态 LangGraph 融合（src/agent/multimodal/workflow.py）
    │      ├─ 工业视觉异常检测（industrial_anomaly.py + vision.py）
    │      ├─ PLC 软件孪生 8 情景诊断与可回滚修复（plc.py）
    │      ├─ 企业治理与业务域（security.py / face_auth.py / factory.py / knowledge.py / operations.py）
    │
    ├──► 文本诊断图（src/agent/graph.py）
    │      gather_evidence（故障码/手册/工单）→ diagnose（结构化契约 + 引用校验 + 证据门）
    │          ├─ 高置信 → finalize 定稿 + 备件建议
    │          └─ 低置信/无证据 → human_handoff 转人工
    │
    └──► 标准 MCP Server（src/mcp/server.py，stdio JSON-RPC 2.0）
```

```text
robot-maintenance-assistant/
├── main.py                      # 统一入口：workbench / mcp / api / ui / check / ingest / eval
├── src/
│   ├── config.py / schemas.py / feedback.py / demo.py
│   ├── llm/client.py            # OpenAI 兼容模型网关
│   ├── rag/                     # 混合检索（工业标识符分词 + RRF）+ 引用校验 + 证据门
│   ├── agent/                   # LangGraph 诊断图 + 工具层 + multimodal/
│   ├── mcp/server.py            # 标准 MCP stdio Server（v0.8 新增）
│   ├── workbench/               # 工作台后端：app / agent / plc / security / face_auth /
│   │                            #   factory / knowledge / operations / vision / industrial_anomaly
│   ├── evals/                   # 30 例评测集管理 + LLM-as-Judge
│   └── api/main.py              # FastAPI 文本诊断接口
├── frontend/                    # 工作台前端（SPA + 摄像头 + 视觉热力图 + 人脸门禁）
├── ui/app.py                    # Streamlit 文本诊断与零依赖演示界面
├── scripts/                     # 入库 / 评测 / 离线检索指标门禁 / 备份恢复 / YOLO 训练
├── data/                        # knowledge/（脱敏样例）· models/ · workbench/（SQLite）
├── evals/                       # eval_set.json（30 条）+ reports/（本地生成）
├── tests/                       # 141 项 Python 自动化测试 + 20 项 Playwright 浏览器 E2E 测试
└── docs/                        # PRD、架构设计、企业试点与验收文档
```

---

## 四、实测验收基线（2026-12-12 核实）

| 验证维度 | 最新实测结果 | 说明与口径 |
|---|---|---|
| Python 自动化测试（`pytest`） | **141 项全绿** | 离线 CI 环境（空 API Key + `PATCHCORE_OFFLINE=1`） |
| 浏览器 E2E 测试（Playwright） | **20 项全绿** | 覆盖统一工作台、摄像头释放、PLC 修复回滚、RBAC 鉴权 |
| 静态代码规范（`ruff check`） | **0 告警** | 覆盖 `src/`、`scripts/`、`tests/`、`main.py` |
| 离线检索质量（`retrieval_metrics.py`） | **MRR@5 = 0.9430**（原 0.7939，+18.8%）；**可检索子集 recall@5 = 0.9091**（22/30） | 全集含 8 条追问/拒答类样本，原口径 `recall@5 = 0.6667`，CI 含退化门禁 |
| LLM-as-Judge 30 例评测 | 平均分 **0.9650**、通过率 **27/30（90%）**、零硬失败 | 在线模型评测报告 `eval-20261206-200042.json` |
| 工作台 API 规模 | **74 个路径 / 84 个操作** | 覆盖多模态、视觉异常检测、人脸门禁、PLC、台账、工单、知识、TPM |

### 本地复现全量检查

```bash
python -m ruff check src scripts tests main.py
python -m pytest
python scripts/retrieval_metrics.py
node --test tests/browser/*.test.cjs
```

---

## 五、合规与安全声明

- 知识库、设备台账与工单数据均为**自造脱敏演示数据**，不指向任何厂商，不使用未授权企业资料。
- 所有诊断、视觉异常检测与 PLC 仿真结果均为**辅助决策建议**，不替代现场工程师专业判断与 LOTO 安全规程。
- 密钥仅通过 `.env` 或环境变量注入，`.gitignore` 已排除，绝不入库；离线环境默认不主动联网下载 ResNet18 权重（需联网下载时可显式设置 `PATCHCORE_ALLOW_DOWNLOAD=1`）。
