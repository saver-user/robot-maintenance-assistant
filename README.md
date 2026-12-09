> **v0.7 企业试点候选版**：在 v0.6 安全能力（实名登录、四角色权限、双人审批、哈希链审计、离线备份恢复）之上，新增四个业务域——设备台账与工单生命周期（含 LOTO 安全门）、知识案例审核发布、TPM 预防性维护与备件库存、工业视觉缺陷标注与 YOLO 导出。工作台 API 从 30 增至 61 个，全量 Python 测试 128 项通过。部署步骤与边界见 [企业试点部署与验收](docs/企业试点部署与验收.md)。**当前尚未完成企业实机及现场验收**：设备与知识为合成示例，通用 YOLO 权重不含工业缺陷类别。开源许可 AGPL-3.0-only，权重和现场数据不随源码发布。

# 工业机器人维修诊断助手（robot-maintenance-assistant）

> 毕业设计 + 求职作品集双用途 · RAG + LangGraph Agent + 结构化输出 + LLM-as-Judge 评测闭环
> 技术定位：可演示、可评测、可溯源的单机维修辅助 MVP；企业试点能力分阶段建设


## v0.5 统一多模态智能体：影像、PLC、现场观察与资料

运行项目根目录下的 **启动维修工作台.cmd**，或执行：

```bat
.venv\Scripts\python.exe main.py workbench
```

浏览器打开 **http://127.0.0.1:8765**。基础页面、现场记录和交接不依赖模型密钥。

- 默认进入“统一智能体”：一份现场任务关联摄像头 / 上传图像、PLC 仿真采样、人工观察和知识片段，由同一个 LangGraph 流程生成带引用的报告。
- 可见的工具执行进度、证据冲突与缺失信息、人工确认修复、回读验证、备份恢复、报告历史、工单关联与 JSON 导出。
- 默认本地融合；可明确开启文本模型增强，原图需要单独勾选并配置支持图像的模型。失败时保留本地结果。
- 八个页面：统一智能体、工作概览、视觉取证、PLC 智能体、排障工作台、设备档案、工单交接、知识资料。
- PLC 软件仿真：八种情景、工具诊断轨迹、两类配置修复、回读验证、失败自动恢复、人工回滚、工单关联与 JSON 导出。打开 http://127.0.0.1:8765/#plc 体验；无需模型密钥，无实机连接。
- 摄像头采集：实时预览、设备切换、拍照/重拍，可拍照后自动检测；释放镜头并保存拍摄时间和设备名称。
- YOLO11n 本地 CPU 推理：拍照或上传图片、调整阈值、显示真实检测框和耗时。
- 人工确认后的影像、观察记录与交接内容保存在 SQLite；支持导出 JSON 交接包。
- 固定演示标注明确展示来源，不调用 YOLO，不显示虚构的检测分数。
- 当前是单机开发版：设备和知识为合成示例；通用权重没有机器人缺陷类别，OCR、专用缺陷训练、多用户权限及企业系统对接尚未实现。

统一流程、模型配置和演示步骤见 [统一多模态智能体说明](docs/统一多模态智能体-实现与体验.md)。

详细安装与体验流程见 [工作台使用说明](docs/工作台使用说明.md)；PLC 演示、实现边界和企业接入路线见 [PLC 智能体说明](docs/PLC智能体-仿真使用与企业接入.md)。

## v3 产品与企业试点方向

规划与分阶段落地见 [v3 产品与企业试点方案](docs/PRD-v3-工业机器人维修工作台与企业试点方案.md)。其中多阶段能力已在 v0.7 实现：设备台账与工单生命周期（`src/workbench/factory.py`）、知识案例审核发布（`knowledge.py`）、TPM 与备件（`operations.py`）、工业视觉标注（`vision.py`）。仍属规划/待现场验证的部分：真实 PLC 协议接入、授权厂家手册、专用工业缺陷模型训练指标、多租户隔离与企业现场签字验收。

## 一、项目架构

```
故障现象输入
    │
    ▼
LangGraph 诊断图（状态机）
    1) gather_evidence  多工具取证（故障码 / 手册 / 历史工单）
    2) diagnose         LLM 结构化诊断（Pydantic 契约 + 强制引用溯源）
    3) 置信度路由       ├─ 高置信 → finalize 定稿
                        └─ 低置信 → human_handoff 转人工
    │
    ├─ 工具层：search_manual / query_fault_code / query_work_orders / query_spare_parts
    ├─ 检索层：Chroma 向量检索 + BM25 → RRF 融合重排（向量不可用时自动降级 BM25）
    └─ 输出契约：故障类型 / 原因 / 置信度 / 维修步骤 / 备件建议 / 引用证据 / 转人工标记
```

> 入库与检索共用 `load_knowledge_corpus()`，保证 BM25 与向量语料的切分粒度和 `doc_type`
> 元数据一致；备件建议在 `diagnose` 拿到故障类型后按历史工单统计补充。

**核心差异化**：不是聊天机器人，是"效果被评测证明过"的系统——
引用溯源（每条结论可回查原文）、低置信自动转人工、评测集回归对比。

### 界面与交互（v0.2 体验升级）

- **诊断单式结果**：单号 / 时间 / 耗时 / 置信度环 / 故障类型标签 / 原因排序 / 步骤时间线
- **可溯源证据**：每条结论配来源文档与页码，展开即可核对原文
- **过程可见**：诊断流水线状态实时提示，完成显示真实耗时与工具调用次数
- **异常可读**：401 / 超时 / 网络 / 限流分别给出可执行提示，不抛堆栈
- **闭环可复盘**：诊断历史回看、结果反馈落盘（关联模型与阈值版本）、诊断单可导出 Markdown
- **零依赖演示模式**：未配置 Key 时点「查看演示诊断」即可完整走通全流程，答辩断网也不怕
- **响应式**：窄屏自动压缩栅格与字号，平板/手机可读

## 二、项目技术栈与依赖约束

| 层 | 技术 | 版本约束 |
|---|---|---|
| Agent 编排 | LangGraph | >=1.2.24 |
| LLM 框架 | LangChain / langchain-core | >=1.0 / >=1.8 |
| 模型网关 | langchain-openai（OpenAI 兼容协议，DeepSeek/Qwen/智谱可切换） | >=1.0 |
| 向量检索 | langchain-chroma + rank-bm25（混合检索 RRF 融合）+ 工业标识符分词 + 引用校验/证据门 | — |
| Web 服务 | FastAPI + uvicorn | >=0.115 |
| 演示界面 | Streamlit | >=1.40 |
| 数据契约 | Pydantic v2 + pydantic-settings | >=2.9 |
| 评测 | 自建 LLM-as-Judge（结构化评审） | — |
| 工程化 | pytest / ruff / loguru / Docker + Compose | — |

> 说明：Python 要求 **3.11+**（langchain-core 1.8 要求），本项目 venv 为 **Python 3.12.10**。

## 三、目录结构

```
robot-maintenance-assistant/
├── src/
│   ├── config.py / schemas.py / feedback.py / demo.py
│   ├── llm/client.py          # 统一模型网关（DeepSeek/Claude/OpenAI 兼容）
│   ├── rag/                   # 入库/向量库/混合检索（BM25 兜底）
│   ├── agent/                 # LangGraph 诊断图 + 工具层 + multimodal/
│   ├── workbench/             # 工作台：app/agent/plc/security + factory/knowledge/operations/vision（v0.7）
│   ├── evals/                 # 评测集管理 + LLM-as-Judge
│   └── api/main.py            # FastAPI 诊断服务
├── ui/app.py                  # Streamlit 诊断界面（v0.2 体验版）
├── frontend/                  # 工作台前端（HTML/CSS/JS，约 5000 行）
├── scripts/                   # 一键入库 / 评测 / 视觉数据准备
├── data/                      # knowledge/（脱敏样例）· models/（YOLO11n）· workbench/（SQLite）
├── evals/                     # eval_set.json（30 条）+ reports/（5 份评测报告，含 v1→v2 对比）
├── docs/                      # PRD v2/v3/v3.1 + 工作台/PLC/多模态/技术说明
├── tests/                     # 128 项 Python 测试 + browser/（浏览器测试）
├── main.py                    # 统一入口：默认 workbench，另有 ui/api/ingest/eval/check
├── 启动维修工作台.cmd          # Windows 双击启动
└── .venv/                     # Python 3.12 虚拟环境（已就绪）
```

## 四、快速开始

### 1. 在 PyCharm 中打开（推荐）

1. PyCharm → **File → Open** → 选择本文件夹 `C:\Users\Windows\Desktop\robot-maintenance-assistant`
2. PyCharm 检测到 `.venv` 后会提示使用项目解释器；如未提示：
   **Settings → Project → Python Interpreter → Add Interpreter → Existing →** 选择
   `.venv\Scripts\python.exe`
3. 右键 `main.py` → Run，默认打开统一多模态工作台（或见下方命令）

### 2. 按需配置模型

本地融合、PLC 仿真、工作台和 BM25 检索无需模型密钥。已有 `.env` 时直接编辑；首次配置时才复制 `.env.example`，避免覆盖现有密钥。

- 文本增强：填写 `LLM_BASE_URL`、`LLM_MODEL`、`LLM_API_KEY`。
- 向量检索：独立填写 Embedding 的地址、模型、密钥，再执行入库；未配置或检索失败时使用 BM25。
- 原图理解：独立填写视觉模型配置，并在页面明确开启发送原图；本地 YOLO 不需要模型网关密钥。
- `python main.py check` 只检查配置存在性与本地依赖，不验证网关连通性，不输出密钥。

### 3. 常用命令

**统一入口 `main.py`（推荐，PyCharm 里右键 Run 即可）**

```bash
python main.py          # 统一多模态工作台 http://127.0.0.1:8765（默认）
python main.py ui       # Streamlit 文本诊断/演示 http://127.0.0.1:8501
python main.py check    # 离线自检（Python/依赖/独立模型能力/数据/索引）
python main.py api      # 启动 FastAPI 服务 http://127.0.0.1:8000/docs
python main.py ingest   # 向量入库（仅启用 Embedding 时需要；BM25 无需入库）
python main.py eval     # 跑评测集并生成报告
```

**分模块命令（等价）**

```bash
.venv\Scripts\activate

python scripts/ingest.py                        # 一键入库
python -m streamlit run ui/app.py               # 演示界面
python -m uvicorn src.api.main:app --reload     # API 服务
python scripts/run_eval.py                      # 评测
python -m pytest                                # 后端冒烟与回归测试（离线可跑）
```

## 五、当前完成状态（2026-11-28 核实）

当前为可交互演示的增强 MVP，尚未完成原始 PRD 的全部验收，也未达到企业现场交付条件。详见 [进度检查](docs/项目完成进度检查-2026-11-28.md) 和 [启动与部署修复记录](docs/启动与部署修复-2026-11-28.md)。

| 能力 | 已有结果 | 验收边界 |
|---|---|---|
| 统一多模态工作台 | 影像、PLC、观察、知识汇合；历史、交接与导出 | 依赖样例设备和资料，缺少现场根因验证 |
| 摄像头与 YOLO | 浏览器采集、真实 YOLO11n 本地推理 | 自动测试用模拟摄像头；通用权重未训练工业缺陷 |
| PLC 诊断与修复 | 8 类软件仿真场景；两类配置修复、回读、回滚 | 无实机通信、梯形图诊断或程序修复 |
| 文本诊断与检索 | LangGraph、结构化输出、BM25；可选向量检索 | 文本与 Embedding 配置已解耦；本轮未调用外部模型 |
| 启动与部署 | 默认统一工作台；可配置地址/端口；容器配置已修正 | 完整镜像构建、容器健康、真实 YOLO、仿真修复及重建持久化均已验证；隔离实例运行于 18765 |
| 自动评测 | 30 条样例；平均分 0.7933 → 0.8267 → **0.9650** | 最新通过率 **27/30（90%）**、零硬失败；综合分不等于诊断准确率 |
| 检索与引用质量 | 混合检索 + 引用校验 + 证据门；离线 recall@5=0.667 / MRR=0.794 | CI 含检索退化门禁；越界引用自动剥离 |
| 毕设与求职材料 | 论文提纲、演示脚本、简历草稿 | 正文、视频及部分材料口径仍需完善 |
| 企业试点 | 已有规划 | 鉴权、审批、正式知识管理、现场只读接口及工程师验收待做 |

**本轮验证**（2026-12-06 复验）：106 项 Python 测试通过；Ruff 全量通过；离线检索指标 recall@5=0.667 / MRR=0.794；30 条评测平均分 **0.9650**、通过率 **90%**、零硬失败（报告 `eval-20261206-200042.json`）。测试通过不代表工业缺陷识别精度或实机验证。

**启动**：`python main.py` 或双击 `启动维修工作台.cmd`，打开 http://127.0.0.1:8765。

容器验收结果与当前隔离实例的使用方法见 [容器部署验收](docs/容器部署验收-2026-11-28.md)。容器版可访问 http://127.0.0.1:18765/#agent。

**容器命令**：`docker compose up --build -d`；本机未安装 Compose 插件时使用 `docker-compose up --build -d`。首次构建会下载 Python、CPU 推理依赖；YOLO 权重放在 `data/models` 并以只读目录挂载。默认只映射本机 8765 端口。

## 六、合规声明

- 知识库数据均为**自造脱敏演示数据**，不指向任何品牌，不使用未授权企业数据。
- 系统输出仅为辅助建议，不替代现场专业维修判断。
- 密钥仅从 `.env` 注入，`.gitignore` 已排除，绝不入库。

---

*项目文档：`docs/PRD-工业机器人维修诊断助手.md`（15 段完整 PRD）*
