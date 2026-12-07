# GitHub 同类项目对标与改进路线（2026-12-06）

## 一、对标项目

| 项目 | ★ | 核心架构 | 可借鉴点 |
|---|---|---|---|
| LGDiMaggio/predictive-maintenance-mcp | 125 | MCP server：44 工具+4 prompt；包络谱匹配故障特征频率、ISO 20816-3 严重度；不凭文件名/统计量猜测 | 确定性计算与 LLM 编排分离；结论引用标准条款 |
| Arienax/gxworks-agent | 60 | 三菱 PLC MCP + Web 工控台；CPU 感知 RAG（实体/FTS5-BM25/Dense/LSA）、版本化制品、diff 审核 | 版本化、审核流、结构化事实图谱 |
| yu123-tqy/equipdoc-agent | 49 | LangGraph interrupt/resume 审批、确定性安全门、Demo/Full 显式降级；167 单测、56 例评测 | 高风险工具前审批；缺依赖不静默伪装 |
| jiangnanboy/shuangan 双安 | 17 | 五层架构、国产 LLM/IM、MCP、写操作 propose-confirm、拖拽工作流、Docker、78 后端测试 | 可视化编排 + 两轮确认 |
| camposvinicius/rag-evals | 5 | recall@k/MRR/nDCG + LLM-as-Judge 忠实度 + baseline 回归门禁 + 逐题 diff | 评测做成 PR 门禁（绝对下限 + 相对 max_drop） |
| Wangzihang888/industrial-rag-assistant | 0 | Dense+BM25+RRF+Qwen Reranker+Evidence Gate+Qdrant；工业标识符分词；阶段延迟日志 | 故障码分词；重排 + 拒答双层过滤 |
| zhaoxuejie/moqian-rag-assistant | 1 | pgvector、引用校验（越界剥离）、多版本手册路由；80 例评测（62 可答/9 拒答/9 安全，100% 带引用）；SSE、CI | 服务端引用校验、安全红线只引原文 |
| AikingChoice/industrial-inspection-agent | 0 | LangGraph StateGraph 共享状态+条件边；数据质量门前置；结构化工单；30 单测；Hit@1 95%、MRR@3 0.975 | 质量校验先于诊断；检索指标写入报告 |

补充：plutorion275/radar-diagnostic-assistant 用 ReAct 工具轨迹可视化前端，可借鉴其 Streamlit 调用链展示。

## 二、共性与差异

- **共性**：混合召回+重排、证据门/拒答、引用溯源、HITL、Docker/CI、离线回归集。
- **差异**：高 star 项目不做通用问答，而是 MCP 工具化 + 垂直标准（ISO 20816、CPU 型号）+ 版本化审计；多数仓库 star 很低（新赛道），作品机会大。
- **本项目已覆盖**：LangGraph+RAG+Judge+FastAPI+Streamlit+多模态工作台+PLC 仿真+企业试点鉴权。
- **缺口**：引用校验、评测门禁、检索指标、工业标识符分词。

## 三、改进路线与落地状态

| 优先级 | 改进项 | 成本 | 状态 |
|---|---|---|---|
| P0-1 | 引用校验：生成后逐条校验证据来自检索上下文，越界剥离 | 低 | 待落地 |
| P0-2 | 证据门：检索分数/条数双门，不达标固定拒答转人工 | 低 | 待落地 |
| P0-3 | 评测 CI 化：golden set 分类 + 检索指标 + baseline 门禁 | 中 | 待落地 |
| P1-4 | 工业标识符分词：jieba 自定义词典收录故障码/轴号 | 低 | 待评估 |
| P1-5 | 结构化输出 + 可审计轨迹：Streamlit 展示工具调用参数与原始输出 | 中 | 部分已有 |
| P1-6 | HITL：停机/写 PLC/派工单 LangGraph interrupt 两轮确认 | 中 | workbench 已有部分 |
| P2-7 | 长会话：checkpoint 持久化 + 摘要 + 历史搜索 | 中 | 待评估 |
| P2-8 | MCP 化与版本路由 | 高 | 长期路线 |
| P2-9 | 可观测与降级：/health、阶段延迟日志、Demo/Full 显式标注 | 低 | 部分已有 |
