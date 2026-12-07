"""Streamlit 演示界面（PRD FR-11）。

启动: python main.py  （或 python -m streamlit run ui/app.py）
"""

import json
import math
import sys
import time
from datetime import datetime
from pathlib import Path

# 保证项目根在 sys.path（streamlit 从任意目录启动均可运行）
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import streamlit as st  # noqa: E402

from src.agent.graph import run_diagnosis  # noqa: E402
from src.config import diagnosis_ready, embedding_ready, settings  # noqa: E402
from src.demo import demo_meta, demo_outcome  # noqa: E402
from src.feedback import save_feedback  # noqa: E402
from src.schemas import DiagnosisRequest  # noqa: E402

st.set_page_config(
    page_title="工业机器人维修诊断助手",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ============================ 视觉系统 ============================
CSS = """
<style>
:root{
  --ink:#10293F; --ink2:#33506B; --muted:#6B7F92;
  --line:#E2E8F0; --card:#FFFFFF;
  --brand:#12456B; --amber:#D97706; --green:#15803D; --red:#B42318;
}
.stApp{background:linear-gradient(180deg,#F7FAFD 0%,#EFF4F9 100%);}
.block-container{padding-top:1.4rem;padding-bottom:3rem;max-width:1240px;}
h1,h2,h3,h4{color:var(--ink);letter-spacing:-.01em;}
hr{border-color:var(--line);}

/* Hero */
.rm-hero{
  background:linear-gradient(120deg,#0E3350 0%,#12456B 55%,#1B5F86 100%);
  border-radius:18px;padding:26px 30px 24px;margin-bottom:18px;
  box-shadow:0 10px 30px rgba(16,45,71,.18);position:relative;overflow:hidden;
}
.rm-hero:after{
  content:"";position:absolute;right:-60px;top:-60px;width:260px;height:260px;
  border-radius:50%;background:radial-gradient(circle,rgba(255,255,255,.14),transparent 65%);
}
.rm-kicker{font-size:11px;letter-spacing:.18em;color:#9FC3DA;font-weight:600;margin-bottom:8px;}
.rm-hero h1{color:#FFFFFF;font-size:30px;margin:0 0 6px;font-weight:700;}
.rm-hero p{color:#C7DCEA;font-size:14px;margin:0;}
.rm-pills{margin-top:14px;display:flex;gap:8px;flex-wrap:wrap;}
.rm-pill{
  font-size:11.5px;padding:4px 10px;border-radius:999px;
  background:rgba(255,255,255,.12);color:#E4F0F8;border:1px solid rgba(255,255,255,.18);
}
.rm-pill.ok{background:rgba(34,197,94,.18);border-color:rgba(34,197,94,.35);color:#C7F3D6;}

/* 卡片（用于 metric 等独立块） */
.rm-card{
  background:var(--card);border:1px solid var(--line);border-radius:14px;
  padding:15px 16px;box-shadow:0 1px 2px rgba(16,41,63,.04),0 8px 22px rgba(16,41,63,.05);
  margin-bottom:10px;
}
.rm-stat .k{font-size:11.5px;color:var(--muted);letter-spacing:.04em;margin-bottom:6px;}
.rm-stat .v{font-size:19px;font-weight:700;color:var(--ink);line-height:1.2;}
.rm-stat .s{font-size:11px;color:var(--muted);margin-top:4px;line-height:1.5;}

/* Streamlit 原生 bordered container 统一成卡片 */
div[data-testid="stVerticalBlockBorderWrapper"]{
  background:var(--card);border-radius:14px;
  box-shadow:0 1px 2px rgba(16,41,63,.04),0 8px 22px rgba(16,41,63,.05);
}
div[data-testid="stVerticalBlockBorderWrapper"] > div{
  border:1px solid var(--line);border-radius:14px;padding:14px 16px;
}

/* 分节标题 */
.rm-sec{
  display:flex;align-items:center;gap:8px;font-size:13px;font-weight:700;
  color:var(--ink);letter-spacing:.02em;margin:2px 0 10px;
}
.rm-sec:before{content:"";width:3px;height:14px;border-radius:2px;background:var(--amber);}

/* 结果单头 */
.rm-report-head{
  display:flex;justify-content:space-between;align-items:flex-start;
  padding-bottom:12px;border-bottom:1px dashed var(--line);margin-bottom:12px;
}
.rm-report-id{font-size:11.5px;color:var(--muted);letter-spacing:.04em;line-height:1.7;}
.rm-tag{
  display:inline-block;font-size:11.5px;padding:3px 9px;border-radius:6px;
  background:#EAF3F9;color:#12456B;font-weight:600;margin-top:4px;
}
.rm-tag.warn{background:#FDF3E7;color:#9A5B08;}
.rm-tag.bad{background:#FDECEA;color:#9B2C22;}
.rm-tag.ok{background:#EAF6EE;color:#1B5E38;}

/* 原因列表 */
.rm-cause{
  display:flex;gap:10px;align-items:flex-start;padding:9px 10px;border-radius:9px;
  background:#F8FAFC;border:1px solid #EDF2F7;margin-bottom:7px;
}
.rm-cause-i{
  flex:0 0 22px;height:22px;border-radius:50%;background:#12456B;color:#fff;
  font-size:11.5px;font-weight:700;display:flex;align-items:center;justify-content:center;
}
.rm-cause-t{font-size:13.5px;color:#1F3A52;line-height:1.55;}

/* 步骤时间线 */
.rm-step{display:flex;gap:12px;padding:3px 0 12px;position:relative;}
.rm-step:not(:last-child):before{
  content:"";position:absolute;left:10px;top:25px;bottom:0;width:1px;background:var(--line);
}
.rm-step-n{
  flex:0 0 21px;height:21px;border-radius:50%;border:1.5px solid #B9CAD9;color:#4A6479;
  font-size:11px;font-weight:700;display:flex;align-items:center;justify-content:center;
  background:#fff;z-index:1;
}
.rm-step-t{font-size:13.5px;color:#1F3A52;line-height:1.6;padding-top:1px;}

/* 提示条 */
.rm-alert{
  border-radius:11px;padding:11px 13px;font-size:13px;line-height:1.6;
  display:flex;gap:9px;align-items:flex-start;margin:8px 0 4px;
}
.rm-alert .ico{font-weight:800;font-size:13px;line-height:1.6;}
.rm-alert .txt{font-size:12.8px;line-height:1.65;}
.rm-alert.warn{background:#FFF8EC;border:1px solid #F3DDB9;}
.rm-alert.warn .ico,.rm-alert.warn .txt{color:#7A4B08;}
.rm-alert.bad{background:#FEF3F2;border:1px solid #F5CFCB;}
.rm-alert.bad .ico,.rm-alert.bad .txt{color:#8E2B21;}
.rm-alert.ok{background:#F0F9F3;border:1px solid #CBE8D5;}
.rm-alert.ok .ico,.rm-alert.ok .txt{color:#1B5E38;}

/* 空状态 */
.rm-empty{
  border:1.5px dashed #C9D6E3;border-radius:14px;background:#FBFCFE;
  padding:36px 24px;text-align:center;
}
.rm-empty .t{font-size:15px;font-weight:600;color:#3B556C;margin-bottom:6px;}
.rm-empty .d{font-size:12.5px;color:var(--muted);line-height:1.8;}
.rm-flow{display:flex;justify-content:center;gap:8px;flex-wrap:wrap;margin-top:16px;}
.rm-flow span{
  font-size:11.5px;color:#5B7688;background:#EFF4F9;border:1px solid #DFE8F0;
  padding:5px 10px;border-radius:999px;
}

/* 输入控件 */
[data-testid="stTextArea"] textarea{
  border-radius:11px;border:1px solid var(--line);font-size:13.5px;line-height:1.6;
}
[data-testid="stTextArea"] textarea:focus{
  border-color:#7FA8C4;box-shadow:0 0 0 3px rgba(28,106,147,.10);
}
[data-testid="stSelectbox"]>div>div{border-radius:10px;}
.stButton>button{border-radius:10px;font-weight:600;font-size:13.5px;}
.stButton>button[kind="primary"]{
  background:linear-gradient(135deg,#12456B,#1C6A93);border:none;padding:.55rem 1rem;
}
.stButton>button[kind="primary"]:hover{filter:brightness(1.08);}
.stDownloadButton>button{border-radius:10px;font-weight:600;}

/* 侧栏 */
[data-testid="stSidebar"]{background:#FBFCFE;border-right:1px solid var(--line);}

/* 响应式 */
@media (max-width:820px){
  .block-container{padding-left:.9rem;padding-right:.9rem;}
  .rm-hero{padding:20px 18px;border-radius:14px;}
  .rm-hero h1{font-size:22px;}
  .rm-hero p{font-size:12.5px;}
  .rm-card{padding:13px 14px;}
  .rm-stat .v{font-size:16px;}
  div[data-testid="stVerticalBlockBorderWrapper"] > div{padding:12px 12px;}
}
</style>
"""
st.markdown(CSS, unsafe_allow_html=True)


# ============================ 工具函数 ============================
def esc(text: object) -> str:
    """HTML 转义，防止用户输入破坏页面结构。"""
    return (
        str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def ring_svg(ratio: float) -> str:
    """置信度环（纯 SVG，无外部依赖）。"""
    ratio = max(0.0, min(1.0, ratio))
    r = 46
    circumference = 2 * math.pi * r
    dash = circumference * ratio
    color = "#15803D" if ratio >= 0.75 else ("#D97706" if ratio >= 0.6 else "#B42318")
    return (
        f'<svg width="118" height="118" viewBox="0 0 118 118" role="img" '
        f'aria-label="置信度">'
        f'<circle cx="59" cy="59" r="{r}" fill="none" stroke="#E7EDF3" stroke-width="9"/>'
        f'<circle cx="59" cy="59" r="{r}" fill="none" stroke="{color}" stroke-width="9" '
        f'stroke-linecap="round" stroke-dasharray="{dash:.1f} '
        f'{circumference - dash:.1f}" transform="rotate(-90 59 59)"/>'
        f'<text x="59" y="56" text-anchor="middle" font-size="23" font-weight="700" '
        f'fill="#10293F">{ratio * 100:.0f}%</text>'
        f'<text x="59" y="74" text-anchor="middle" font-size="10.5" '
        f'fill="#6B7F92">置信度</text></svg>'
    )


def friendly_error(exc: Exception) -> str:
    """把后端异常翻译成可执行提示，而不是把堆栈丢给用户。"""
    msg = str(exc)
    low = msg.lower()
    if "401" in msg or "unauthorized" in low or "invalid api key" in low:
        return "模型鉴权失败：请检查 .env 中的 LLM_API_KEY / EMBEDDING_API_KEY 是否有效。"
    if "timeout" in low or "timed out" in low:
        return "模型响应超时：网络较慢或服务繁忙，请稍后重试（已保留你的输入）。"
    if "connection" in low or "connect" in low:
        return "无法连接模型服务：请检查网络或 .env 中的 base_url 配置。"
    if "rate" in low and "limit" in low:
        return "触发模型限流：请降低频率后重试。"
    return f"诊断未完成：{msg[:160]}"


def markdown_report(meta: dict, diag: dict) -> str:
    """生成可下载的诊断单（Markdown）。"""
    lines = [
        "# 工业机器人维修诊断单",
        "",
        f"- 单号：{meta['report_id']}",
        f"- 时间：{meta['time']}",
        f"- 机型：{meta['robot_model']}",
        f"- 耗时：{meta['elapsed']:.1f}s",
        f"- 故障现象：{meta['fault']}",
        "",
        "## 诊断结论",
        f"- 故障类型：{diag.get('fault_type', '未判定')}",
        f"- 置信度：{float(diag.get('confidence', 0) or 0):.0%}",
        f"- 建议转人工：{'是' if diag.get('need_human') else '否'}",
        "",
        "## 可能原因（按可能性排序）",
    ]
    for i, cause in enumerate(diag.get("possible_causes", []), 1):
        lines.append(f"{i}. {cause}")
    lines += ["", "## 维修步骤"]
    for i, step in enumerate(diag.get("repair_steps", []), 1):
        lines.append(f"{i}. {step}")
    spare_parts = str(diag.get("spare_parts", "") or "")
    if spare_parts and "（暂无" not in spare_parts and "未加载" not in spare_parts:
        lines += ["", "## 备件准备建议", f"依据同类历史工单：{spare_parts}"]
    lines += ["", "## 引用证据"]
    for ev in diag.get("evidence", []):
        lines.append(f"- [{ev.get('source_doc', '未知来源')}] {ev.get('quote', '')}")
    if diag.get("notes"):
        lines += ["", "## 备注", diag["notes"]]
    lines += ["", "---", "本诊断仅为辅助建议，不替代现场专业判断。"]
    return "\n".join(lines)


def latest_eval() -> dict | None:
    """读取最近一次评测报告。"""
    report_dir = ROOT / "evals" / "reports"
    files = sorted(report_dir.glob("eval-*.json"))
    if not files:
        return None
    try:
        return json.loads(files[-1].read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None


def knowledge_stats() -> tuple[int, bool]:
    """知识库文件数 + 向量索引是否已建立。"""
    kdir = ROOT / "data" / "knowledge"
    n = len([p for p in kdir.glob("*") if p.is_file()]) if kdir.exists() else 0
    chroma = ROOT / "data" / "chroma"
    has_index = chroma.exists() and any(chroma.iterdir())
    return n, has_index


def alert(kind: str, text: str) -> None:
    icon = {"warn": "!", "bad": "!", "ok": "i"}[kind]
    st.markdown(
        f'<div class="rm-alert {kind}"><span class="ico">{icon}</span>'
        f'<span class="txt">{esc(text)}</span></div>',
        unsafe_allow_html=True,
    )


def init_state() -> None:
    st.session_state.setdefault("outcome", None)
    st.session_state.setdefault("meta", None)
    st.session_state.setdefault("history", [])
    st.session_state.setdefault("last_error", None)
    st.session_state.setdefault("draft", "")


init_state()
doc_count, has_index = knowledge_stats()
history: list[dict] = st.session_state["history"]

online_ready = diagnosis_ready()
vectors_configured = embedding_ready()

# ============================ 侧栏 ============================
with st.sidebar:
    st.markdown('<div class="rm-sec">系统状态</div>', unsafe_allow_html=True)
    index_text = (
        ("已建立" if has_index else "未建立，可运行 ingest")
        if vectors_configured else "未启用，使用 BM25"
    )
    st.markdown(
        f'<div class="rm-card rm-stat">'
        f'<div class="k">知识库</div><div class="v">{doc_count} 份文档</div>'
        f'<div class="s">向量索引：{index_text}</div></div>',
        unsafe_allow_html=True,
    )
    st.markdown(
        f'<div class="rm-card rm-stat">'
        f'<div class="k">当前模型</div><div class="v">{esc(settings.llm_model)}</div>'
        f'<div class="s">Embedding：{esc(settings.embedding_model)}</div></div>',
        unsafe_allow_html=True,
    )
    st.markdown(
        f'<div class="rm-card rm-stat">'
        f'<div class="k">转人工阈值</div>'
        f'<div class="v">{settings.confidence_threshold:.2f}</div>'
        f'<div class="s">低于该值自动建议人工复核</div></div>',
        unsafe_allow_html=True,
    )

    st.markdown('<div class="rm-sec" style="margin-top:16px">诊断历史</div>',
                unsafe_allow_html=True)
    if not history:
        st.caption("本次会话暂无记录")
    else:
        for idx, item in enumerate(reversed(history[-6:])):
            label = f"{item['time'][11:16]} · {item['fault'][:16]}"
            if st.button(label, key=f"hist_{idx}", use_container_width=True):
                st.session_state["outcome"] = item["outcome"]
                st.session_state["meta"] = item["meta"]
                st.session_state["last_error"] = None
                st.rerun()

    st.markdown('<div class="rm-sec" style="margin-top:16px">评测报告</div>',
                unsafe_allow_html=True)
    report = latest_eval()
    if not report:
        st.caption("尚未运行评测（python main.py eval）")
    else:
        summary = report.get("summary", {})
        st.markdown(
            f'<div class="rm-card rm-stat">'
            f'<div class="k">最近一次 LLM-as-Judge</div>'
            f'<div class="v">{float(summary.get("avg_score", 0)):.2f} 平均分</div>'
            f'<div class="s">通过率 '
            f'{float(summary.get("pass_rate", 0)) * 100:.0f}% · '
            f'样本 {summary.get("total", 0)} 条</div></div>',
            unsafe_allow_html=True,
        )

    st.markdown('<div class="rm-sec" style="margin-top:16px">使用须知</div>',
                unsafe_allow_html=True)
    st.caption(
        "本系统输出为辅助建议，不替代现场专业判断。"
        "涉及停机、上锁挂牌（LOTO）的作业须遵守企业安全规程。"
    )

# ============================ 顶部 ============================
pill_cls = "rm-pill ok" if has_index else "rm-pill"
st.markdown(
    f'<div class="rm-hero">'
    f'<div class="rm-kicker">INDUSTRIAL ROBOT DIAGNOSTICS</div>'
    f'<h1>工业机器人维修诊断助手</h1>'
    f'<p>多工具取证 · 结构化诊断 · 引用可溯源 · 低置信自动转人工</p>'
    f'<div class="rm-pills">'
    f'<span class="{pill_cls}">知识库 {"可检索" if doc_count else "待补充"}</span>'
    f'<span class="rm-pill">LangGraph Agent</span>'
    f'<span class="rm-pill">置信阈值 {settings.confidence_threshold:.2f}</span>'
    f'<span class="rm-pill">本次会话 {len(history)} 次诊断</span>'
    f'<span class="rm-pill">{"在线诊断" if online_ready else "演示模式"}</span>'
    f'</div></div>',
    unsafe_allow_html=True,
)

if not online_ready:
    alert(
        "warn",
        "未检测到有效模型 Key：可先点「查看演示诊断」体验完整流程（零依赖）。"
        "真实诊断需配置 LLM_API_KEY、LLM_BASE_URL 和 LLM_MODEL。Embedding 为可选能力。",
    )

if online_ready and not vectors_configured:
    alert("warn", "文本模型已配置；Embedding 未配置，使用本地 BM25 检索，不影响文本诊断。")

m1, m2, m3, m4 = st.columns(4)
metrics = [
    ("知识库文档", f"{doc_count}", "自造脱敏样例数据"),
    ("检索模式", "向量 + BM25" if vectors_configured and has_index else "BM25",
     "向量不可用时使用关键词检索"),
    ("诊断链路", "4 节点", "取证 → 诊断 → 路由"),
    ("输出校验", "Schema", "Pydantic 强约束"),
]
for col, (k, v, s) in zip((m1, m2, m3, m4), metrics, strict=True):
    with col:
        st.markdown(
            f'<div class="rm-card rm-stat"><div class="k">{k}</div>'
            f'<div class="v">{v}</div><div class="s">{s}</div></div>',
            unsafe_allow_html=True,
        )

# ============================ 主体 ============================
left, right = st.columns([0.85, 1.15], gap="large")

with left:
    with st.container(border=True):
        st.markdown('<div class="rm-sec">故障录入</div>', unsafe_allow_html=True)

        robot_model = st.selectbox(
            "设备机型",
            ["generic-six-axis"],
            help="本期锁定六轴关节机器人（通用机型，不指向具体品牌）",
        )
        fault = st.text_area(
            "故障现象描述",
            value=st.session_state["draft"],
            placeholder="例：3 号关节运行时异响，伴随 E1001 报警，温度比平时高",
            height=132,
            help="建议包含：哪个关节、什么现象、有无报警码、发生工况",
        )

        st.caption("快速示例")
        examples = [
            ("关节过温", "夏季下午频繁报 E1001 关节过温，摸控制柜发烫"),
            ("编码器丢通讯", "随机停机报 E2001，振动时容易复现"),
            ("立姿下滑", "1 号轴立姿停靠时缓慢下滑约 2mm/小时"),
        ]
        ex_cols = st.columns(3)
        for col, (label, text) in zip(ex_cols, examples, strict=True):
            with col:
                if st.button(label, key=f"ex_{label}", use_container_width=True):
                    st.session_state["draft"] = text
                    st.rerun()

        st.markdown("<div style='height:8px'></div>", unsafe_allow_html=True)
        btn1, btn2 = st.columns([1.3, 1])
        with btn1:
            run_clicked = st.button("开始诊断", type="primary", use_container_width=True)
        with btn2:
            demo_clicked = st.button("查看演示诊断", use_container_width=True)

    if st.session_state["last_error"]:
        alert("bad", st.session_state["last_error"])

    if demo_clicked:
        demo = demo_meta()
        st.session_state["outcome"] = demo_outcome()
        st.session_state["meta"] = demo
        st.session_state["last_error"] = None
        history.append(
            {"time": demo["time"], "fault": demo["fault"],
             "outcome": st.session_state["outcome"], "meta": demo}
        )
        st.rerun()

    if run_clicked:
        st.session_state["draft"] = fault
        if not online_ready:
            alert(
                "warn",
                "当前为演示模式：未配置有效 API Key，无法调用真实模型。"
                "可点「查看演示诊断」体验完整流程；填好 .env 后重启即可在线诊断。",
            )
        elif not fault.strip():
            alert("warn", "请先描述故障现象，再开始诊断。")
        else:
            started = time.perf_counter()
            with st.status("诊断流水线运行中", expanded=True) as status:
                st.write("· 多工具取证：故障码 / 手册 / 历史工单")
                try:
                    outcome = run_diagnosis(
                        DiagnosisRequest(
                            fault_description=fault.strip(), robot_model=robot_model
                        )
                    )
                    elapsed = time.perf_counter() - started
                    st.write("· 结构化诊断：Pydantic 契约校验通过")
                    st.write("· 置信度路由：处置建议已生成")
                    status.update(
                        label=f"诊断完成 · 耗时 {elapsed:.1f}s",
                        state="complete",
                        expanded=False,
                    )
                    now = datetime.now()
                    meta = {
                        "report_id": f"DX-{now:%Y%m%d-%H%M%S}",
                        "time": now.strftime("%Y-%m-%d %H:%M"),
                        "robot_model": robot_model,
                        "elapsed": elapsed,
                        "fault": fault.strip(),
                    }
                    st.session_state["outcome"] = outcome
                    st.session_state["meta"] = meta
                    st.session_state["last_error"] = None
                    history.append(
                        {
                            "time": meta["time"],
                            "fault": fault.strip(),
                            "outcome": outcome,
                            "meta": meta,
                        }
                    )
                    st.rerun()
                except Exception as exc:  # noqa: BLE001
                    status.update(label="诊断失败", state="error", expanded=False)
                    st.session_state["last_error"] = friendly_error(exc)

with right:
    outcome = st.session_state["outcome"]
    meta = st.session_state["meta"]

    if not outcome or not meta:
        st.markdown(
            '<div class="rm-empty">'
            '<div class="t">等待故障录入</div>'
            '<div class="d">左侧描述现象后开始诊断，系统会依次完成：<br/>'
            '多工具取证 → 结构化诊断 → 置信度路由</div>'
            '<div class="rm-flow">'
            '<span>1 提取故障码</span><span>2 检索手册与工单</span>'
            '<span>3 生成原因排序</span><span>4 引用溯源</span>'
            '</div></div>',
            unsafe_allow_html=True,
        )
    else:
        diag = outcome.get("diagnosis", {}) or {}
        confidence = float(diag.get("confidence", 0) or 0)
        need_human = bool(diag.get("need_human"))
        fault_type = str(diag.get("fault_type", "未判定"))
        evidence = diag.get("evidence", []) or []
        causes = diag.get("possible_causes", []) or []
        steps = diag.get("repair_steps", []) or []
        spare_parts = str(diag.get("spare_parts", "") or "")
        trace = outcome.get("tool_trace", []) or []

        with st.container(border=True):
            status_tag = "bad" if need_human else "ok"
            status_text = "需人工复核" if need_human else "可自主处置"
            demo_badge = (
                '<span class="rm-tag warn" style="margin-left:8px">演示数据</span>'
                if meta.get("is_demo")
                else ""
            )
            st.markdown(
                f'<div class="rm-report-head"><div>'
                f'<div class="rm-report-id">DIAGNOSIS REPORT · {meta["report_id"]}'
                f'{demo_badge}</div>'
                f'<div class="rm-report-id">{meta["time"]} · '
                f'机型 {esc(meta["robot_model"])} · 耗时 {meta["elapsed"]:.1f}s</div>'
                f'</div><div style="text-align:right">'
                f'<span class="rm-tag {status_tag}">{status_text}</span>'
                f'</div></div>',
                unsafe_allow_html=True,
            )

            c1, c2 = st.columns([0.34, 0.66])
            with c1:
                st.markdown(ring_svg(confidence), unsafe_allow_html=True)
            with c2:
                tag_cls = "warn" if fault_type in ("电气", "控制") else ""
                st.markdown(
                    f'<div class="rm-report-id">故障类型</div>'
                    f'<span class="rm-tag {tag_cls}" style="font-size:13.5px">'
                    f'{esc(fault_type)}</span>'
                    f'<div class="rm-report-id" style="margin-top:10px">判定依据</div>'
                    f'<div style="font-size:12.5px;color:#4A6479;line-height:1.7">'
                    f'检索证据 {len(evidence)} 条 · 工具调用 {len(trace)} 次 · '
                    f'候选原因 {len(causes)} 个</div>',
                    unsafe_allow_html=True,
                )

            st.markdown(
                '<div class="rm-sec" style="margin-top:14px">可能原因（按可能性排序）</div>',
                unsafe_allow_html=True,
            )
            if causes:
                rows = "".join(
                    f'<div class="rm-cause"><div class="rm-cause-i">{i}</div>'
                    f'<div class="rm-cause-t">{esc(c)}</div></div>'
                    for i, c in enumerate(causes, 1)
                )
                st.markdown(rows, unsafe_allow_html=True)
            else:
                alert("warn", "未生成候选原因，建议转人工复核。")

            st.markdown('<div class="rm-sec" style="margin-top:14px">维修步骤</div>',
                        unsafe_allow_html=True)
            if steps:
                step_html = "".join(
                    f'<div class="rm-step"><div class="rm-step-n">{i}</div>'
                    f'<div class="rm-step-t">{esc(s)}</div></div>'
                    for i, s in enumerate(steps, 1)
                )
                st.markdown(step_html, unsafe_allow_html=True)
            else:
                st.caption("暂无步骤建议")

            if spare_parts and "（暂无" not in spare_parts and "未加载" not in spare_parts:
                st.markdown('<div class="rm-sec" style="margin-top:14px">备件准备建议</div>',
                            unsafe_allow_html=True)
                st.caption(f"依据同类历史工单：{spare_parts}")

            st.markdown('<div class="rm-sec" style="margin-top:14px">引用证据（可溯源）</div>',
                        unsafe_allow_html=True)
            if evidence:
                for ev in evidence:
                    page = ev.get("page")
                    suffix = f" · P{page}" if page else ""
                    with st.expander(f"{ev.get('source_doc', '未知来源')}{suffix}"):
                        st.markdown(f"> {ev.get('quote', '')}")
            else:
                alert("warn", "无引用证据——依据不足，已按规则标记转人工。")

            if diag.get("notes"):
                alert("ok", str(diag["notes"]))

            if need_human:
                alert(
                    "bad",
                    f"置信度低于阈值（{settings.confidence_threshold:.2f}），"
                    f"建议转人工工程师复核。已检索的原始资料保留在证据区，可直接交接。",
                )

        st.download_button(
            "导出诊断单（Markdown）",
            data=markdown_report(meta, diag),
            file_name=f"{meta['report_id']}.md",
            mime="text/markdown",
            use_container_width=True,
        )

        # ---------- 反馈闭环 ----------
        with st.container(border=True):
            st.markdown('<div class="rm-sec">结果反馈</div>', unsafe_allow_html=True)
            st.caption("反馈会关联模型与阈值版本落盘，用于案例沉淀与效果复盘。")
            with st.form("feedback_form", clear_on_submit=True):
                adopted = st.radio(
                    "本次诊断是否有帮助",
                    ["已采用", "部分参考", "未采用"],
                    index=None,
                    horizontal=True,
                )
                actual_cause = st.text_input(
                    "实际原因（可选）", placeholder="例：3 号关节 RV 减速器磨损"
                )
                note = st.text_area(
                    "补充说明（可选）", height=68,
                    placeholder="例：现场复位后仍复现，已更换备件",
                )
                submitted = st.form_submit_button("提交反馈", use_container_width=True)
                if submitted:
                    if adopted is None:
                        st.warning("请先选择诊断是否有帮助。")
                    else:
                        save_feedback(
                            fault_description=meta["fault"],
                            diagnosis=diag,
                            actual_cause=actual_cause.strip(),
                            adopted=adopted,
                            note=note.strip(),
                        )
                        st.success("反馈已记录，案例库新增一条，可用于后续复盘。")
