import { initSecurity } from "./security.js";
await initSecurity();
import { initFaceAuth } from "./face-auth.js?v=1.0.0";
await initFaceAuth();
import { CameraController } from "./camera.js";
import { initPLC } from "./plc.js?v=0.9.1";
import { initAgent } from "./agent.js?v=0.9.1";

("use strict");
const $ = (s) => document.querySelector(s);
const $$ = (s) => [...document.querySelectorAll(s)];
const urlParams = new URLSearchParams(location.search);
const state = {
  data: null,
  result: null,
  file: null,
  videoFile: null,
  videoReport: null,
  activeVideoFrame: -1,
  visionEngine: null,
  liveInspecting: false,
  liveBusy: false,
  liveTimer: null,
  busy: false,
  view: "vision",
  selected: -1,
  capture: null,
  cameraOpen: false,
  capturing: false,
  orderId: urlParams.get("order") || "WO-DEMO-014",
  deviceId: urlParams.get("device") || "RB-014",
  lastSyncedOrderId: null,
  checklist: null,
  annotations: [],
  draftBbox: null,
  drawMode: false,
  drawing: null,
};
const views = {
  agent: [
    "MULTIMODAL AGENT · 统一多模态诊断",
    "统一多模态诊断",
    "汇合现场影像、PLC 仿真采样、人工观察与知识库检索，在单一任务中完成证据分析与可回滚验证。",
    "统一智能体",
  ],
  plc: [
    "PLC DIAGNOSTIC AGENT · 控制系统诊断",
    "PLC 与机器人联合排障",
    "基于确定性软件仿真关联 I/O、心跳与握手信号，所有配置变更支持预演、回读验证与备份回滚。",
    "PLC 智能体",
  ],
  vision: [
    "VISUAL EVIDENCE · 视觉取证与异常检测",
    "视觉取证与异常检测",
    "支持摄像头实时巡检、故障视频抽帧与 PatchCore / ORB-SSIM 异常热力图分析，经人工核对后关联工单。",
    "视觉取证",
  ],
  overview: [
    "MAINTENANCE OVERVIEW · 维修概览",
    "维修工作概览",
    "集中监控设备台账、活跃维修工单队列、MTTR 停机统计、TPM 逾期保养与低库存备件预警。",
    "工作概览",
  ],
  diagnosis: [
    "DIAGNOSTIC WORKSPACE · 交互式排障",
    "交互式排障工作台",
    "按 LOTO 安全前检、AI 循证辅助诊断与假设排除检查单推进现场排查，完整保留未决事实。",
    "排障工作台",
  ],
  devices: [
    "DEVICE CONTEXT · 设备档案",
    "设备资产台账",
    "维护机器人资产编号、产线工位、控制器与固件版本，为诊断与检索提供准确设备上下文。",
    "设备档案",
  ],
  handoff: [
    "WORK ORDER HANDOFF · 工单交接",
    "工单闭环与跨班次交接",
    "管理工单全生命周期流转、跨班次交接、领用备件扣减、试机验收关闭与复发重开。",
    "工单交接",
  ],
  operations: [
    "TPM & SPARE PARTS · 备件与保养",
    "TPM 保养与备件库存",
    "执行周期性预防点检保养，异常一键转报修工单；维护备件台账与安全库存预警。",
    "备件与保养",
  ],
  knowledge: [
    "KNOWLEDGE SOURCES · 知识资料",
    "知识库与案例治理",
    "管理维修经验案例草稿审核发布、撤回及企业受控 PDF/Markdown 手册解析入库。",
    "知识资料",
  ],
};
function el(tag, cls, text) {
  const x = document.createElement(tag);
  if (cls) x.className = cls;
  if (text !== undefined) x.textContent = text;
  return x;
}
let toastTimer;
function toast(message, error = false) {
  const t = $("#toast");
  t.textContent = message;
  t.classList.toggle("error", error);
  t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (t.hidden = true), error ? 7000 : 4500);
}
async function api(path, options = {}) {
  const response = await fetch(path, options);
  let body;
  try {
    body = await response.json();
  } catch {
    throw new Error("服务返回异常，请检查本地服务是否仍在运行");
  }
  if (!response.ok) {
    let detail = body.detail;
    throw new Error(
      typeof detail === "string" ? detail : "提交内容不符合要求，请核对后重试",
    );
  }
  return body;
}
function jsonPost(path, body) {
  return api(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}
function jsonPatch(path, body) {
  return api(path, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}
function activeOrder() {
  const orders = state.data?.orders || [];
  return orders.find((x) => x.id === state.orderId) || orders[0] || null;
}
function activeDevice() {
  const devices = state.data?.devices || [];
  const order = activeOrder();
  return (
    devices.find((d) => d.id === state.deviceId) ||
    (order && devices.find((d) => d.id === order.device)) ||
    devices[0] ||
    null
  );
}
function priorityClass(priority) {
  if (!priority) return "p1";
  if (priority.startsWith("P0")) return "p0";
  if (priority.startsWith("P2")) return "p2";
  return "p1";
}
function statusTone(status) {
  if (status === "已关闭" || status === "运行中") return "good";
  if (status === "处理中") return "neutral";
  return "pending";
}
function workTypeLabel(type) {
  return (
    {
      observe_only: "围栏外观察",
      mechanical_loto: "停机机械 LOTO",
      electrical_live: "带电许可作业",
      parameter_change: "参数核对变更",
    }[type] || type
  );
}
function conclusionLabel(c) {
  return (
    {
      confirmed: "异常命中",
      excluded: "已排除",
      inconclusive: "待复核",
      pending: "待检查",
    }[c] || c
  );
}
function selectView(name) {
  if (!views[name]) name = "agent";
  if (name !== "agent") agentWorkbench.closeCamera();
  if (name !== "vision") {
    closeCamera();
    $("#uploaded-video")?.pause?.();
  }
  state.view = name;
  $$("[data-page]").forEach((x) => (x.hidden = x.dataset.page !== name));
  $$("[data-view]").forEach((x) => {
    x.classList.toggle("active", x.dataset.view === name);
    if (x.dataset.view === name) x.setAttribute("aria-current", "page");
    else x.removeAttribute("aria-current");
  });
  const [eyebrow, title, description, label] = views[name];
  $("#page-eyebrow").textContent = eyebrow;
  $("#page-title").textContent = title;
  $("#page-description").textContent = description;
  $("#breadcrumb-view").textContent = label;
  if (name === "knowledge") loadKnowledge();
  if (name === "plc") plcWorkbench.load();
  if (name === "agent") agentWorkbench.load();
  if (name === "diagnosis" && state.data) loadChecklist();
  if (name === "vision") {
    loadDatasetSummary();
    loadBaselines();
  }
  if (name === "operations") loadOperations();
  if (name === "handoff" && state.data) loadOrderParts();
  history.replaceState(null, "", location.search + "#" + name);
}
$$("[data-view]").forEach((x) =>
  x.addEventListener("click", () => selectView(x.dataset.view)),
);
$$("[data-go]").forEach((x) =>
  x.addEventListener("click", () => selectView(x.dataset.go)),
);
window.addEventListener("hashchange", () => selectView(location.hash.slice(1)));
function formatTime(value) {
  return new Intl.DateTimeFormat("zh-CN", {
    timeZone: "Asia/Shanghai",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).format(new Date(value));
}
async function refresh() {
  state.data = await api("/api/bootstrap");
  renderData();
  $("#sidebar-health").textContent = "已连接";
  $("#sidebar-health").style.color = "#a5d2b5";
  renderModel();
  renderDiagnosisModelState();
}

// 未配置模型时提前说明原因与处理方式，避免点击后才弹出难以理解的 503
function renderDiagnosisModelState() {
  const ready = Boolean(state.data?.capabilities?.text_model);
  const button = $("#run-ai");
  const note = $("#ai-model-note");
  if (!button || !note) return;
  button.disabled = !ready;
  button.title = ready
    ? "调用已配置的文本诊断模型"
    : "当前运行环境未配置文本诊断模型，已禁用";
  note.textContent = ready
    ? "已配置文本诊断模型；调用会访问 .env 中的外部网关，结果须人工复核。"
    : "当前运行环境未配置文本诊断模型，AI 诊断已停用。请在项目根目录 .env 设置 LLM_API_KEY / LLM_BASE_URL / LLM_MODEL 后重启服务；容器环境需通过 env_file 或 -e 注入。现场信息采集与本机证据融合不受影响，可继续使用。";
  note.classList.toggle("model-missing", !ready);
}
function selectedVisionEngine() {
  const m = state.data?.vision;
  if (!state.visionEngine && m) {
    state.visionEngine = m.mechanical_vlm_ready ? "industrial_fusion" : "patchcore_ssim";
  }
  const sel = $("#vision-engine");
  if (sel && state.visionEngine && sel.value !== state.visionEngine) {
    sel.value = state.visionEngine;
  }
  return state.visionEngine || "patchcore_ssim";
}
function engineReady(engine) {
  const m = state.data?.vision;
  if (!m) return false;
  if (engine === "mechanical_vlm") return Boolean(m.mechanical_vlm_ready);
  return Boolean(m.ready);
}
function renderModel() {
  const m = state.data?.vision;
  if (!m) return;
  const engine = selectedVisionEngine();
  const ready = engineReady(engine);
  const isFusion = engine === "industrial_fusion";
  const vlmOk = Boolean(m.mechanical_vlm_ready);

  if ($("#engine-badge")) {
    $("#engine-badge").replaceChildren(
      document.createTextNode(isFusion ? "PatchCore+SSIM+VLM " : "PatchCore+SSIM "),
      el("span", "mini-tag", isFusion ? "FUSION" : "LOCAL"),
    );
  }
  $("#model-name").textContent = isFusion
    ? `${m.backbone || "ResNet18-PatchCore"} + ORB/SSIM + 光流` + (vlmOk ? " + VLM" : "（离线融合）")
    : `${m.backbone || "ResNet18-PatchCore"} + ORB/SSIM（纯本地无监督）`;
  if ($("#model-scope-text")) {
    $("#model-scope-text").textContent = isFusion
      ? "无监督深度特征异常热力图 + ORB 视角对齐/SSIM 残差 + 稠密光流振动分析 + 多模态故障定性"
      : "零外网依赖：本地 ResNet18 PatchCore 特征记忆库热力图 + ORB/SSIM 正常基准比对 + 光流振动分析";
  }
  const banner = $("#model-capability-banner");
  if (banner) {
    banner.className = "ai-meta-box";
    const baseNote =
      m.baseline_count > 0
        ? `当前设备库已建 ${m.baseline_count} 张正常基准图（高精度对比模式）。`
        : "尚未录入正常基准图（当前使用无基准自检热力图；录入 1 张设备正常照可显著提升细微缺陷检出率）。";
    banner.textContent = isFusion
      ? `✓ 已启用四位一体工业异常视觉引擎（PatchCore + ORB/SSIM + 光流${vlmOk ? " + VLM 定性" : ""}）。${baseNote}`
      : `✓ 已启用纯本地离线异常热力图引擎（PatchCore + ORB/SSIM + 光流）。${baseNote}`;
  }
  $("#footer-model").textContent = isFusion
    ? "PatchCore · ORB/SSIM · 光流 · VLM"
    : "PatchCore · ORB/SSIM · 本地离线";
  $("#model-state").textContent = ready ? "已就绪" : "未就绪";
  $("#model-state").className = "status " + (ready ? "good" : "pending");
  if ($("#run-detection-label")) {
    $("#run-detection-label").textContent = state.videoFile
      ? "运行视频光流与异常热力图分析"
      : isFusion
        ? "运行工业融合异常检测"
        : "运行本地 PatchCore+SSIM 热力图检测";
  }
  const runBlocked = !ready || state.busy || state.cameraOpen;
  $("#run-detection").disabled = runBlocked;
  if ($("#run-video-analyze")) {
    $("#run-video-analyze").disabled = !ready || state.busy || !state.videoFile;
  }
  updateCameraControls();
  if (!ready) {
    $("#run-detection").title = "工业视觉引擎初始化中";
  } else if (state.cameraOpen) {
    $("#run-detection").title = "请先拍照、开启实时巡检或关闭摄像头";
  } else if (state.busy) {
    $("#run-detection").title = "正在处理中，请稍候";
  } else {
    $("#run-detection").title = isFusion
      ? "运行 PatchCore 热力图 + ORB/SSIM 基准比对 + VLM 故障定性"
      : "运行纯本地 PatchCore + ORB/SSIM 无监督异常热力图检测";
  }
}
$("#vision-engine")?.addEventListener("change", (e) => {
  state.visionEngine = e.target.value;
  renderModel();
});
async function loadBaselines() {
  const list = $("#baselines-list");
  const badge = $("#baseline-count-badge");
  if (!list) return;
  try {
    const devId = state.deviceId || "RB-014";
    const res = await api(
      "/api/vision/baselines?device_id=" + encodeURIComponent(devId),
    );
    const items = res.baselines || [];
    if (badge) badge.textContent = `${items.length} 张基准 (${devId})`;
    list.replaceChildren();
    if (!items.length) {
      list.append(
        el(
          "p",
          "small-note",
          `设备 ${devId} 尚无正常基准图；点击上方上传 1 张正常状态照即可建立 PatchCore 记忆库。`,
        ),
      );
      return;
    }
    items.forEach((b) => {
      const card = el("div", "baseline-card");
      const thumb = el("img");
      thumb.src = b.image_url;
      thumb.alt = b.label;
      const meta = el("div", "baseline-meta");
      meta.append(
        el("strong", null, b.label),
        el("small", "small-note", `${b.width}×${b.height}`),
      );
      const del = el("button", "text-button", "删除");
      del.type = "button";
      del.onclick = async () => {
        try {
          await api(`/api/vision/baselines/${encodeURIComponent(b.id)}`, {
            method: "DELETE",
          });
          await loadBaselines();
          await refresh();
          toast("已移除该正常基准图");
        } catch (err) {
          toast(err.message, true);
        }
      };
      card.append(thumb, meta, del);
      list.append(card);
    });
  } catch {
    list.replaceChildren(el("p", "small-note", "等待加载设备正常基准库"));
  }
}
$("#baseline-upload")?.addEventListener("change", async (e) => {
  const file = e.target.files?.[0];
  e.target.value = "";
  if (!file) return;
  try {
    const form = new FormData();
    form.append("file", file);
    form.append("device_id", state.deviceId || "RB-014");
    form.append(
      "label",
      $("#baseline-label")?.value.trim() || `${state.deviceId || "RB-014"} 正常基准态`,
    );
    await api("/api/vision/baselines", { method: "POST", body: form });
    if ($("#baseline-label")) $("#baseline-label").value = "";
    await loadBaselines();
    await refresh();
    toast("正常基准图已录入，PatchCore 记忆库与 ORB/SSIM 基准已即时更新");
  } catch (err) {
    toast(err.message, true);
  }
});
async function loadChecklist() {
  const order = activeOrder();
  if (!order) return;
  try {
    state.checklist = await api(
      "/api/orders/" + encodeURIComponent(order.id) + "/checklist",
    );
    renderChecklist();
  } catch (e) {
    toast(e.message, true);
  }
}
function renderChecklist() {
  const data = state.checklist;
  if (!data) return;
  $("#checklist-match-hint").textContent = data.matched_fault_code
    ? "命中故障码 " + data.matched_fault_code
    : "通用安全排查规则";
  $("#checklist-confirmed").textContent =
    "已命中异常 " + data.confirmed_hypotheses.length;
  $("#checklist-excluded").textContent =
    "已排除假设 " + data.excluded_hypotheses.length;

  const recList = $("#checklist-recommended");
  recList.replaceChildren();
  data.recommended_steps.forEach((step, idx) => {
    const card = el("div", "checklist-card status-" + step.status);
    const top = el("div", "checklist-card-top");
    top.append(
      el("strong", null, `${idx + 1}. ${step.step_title}`),
      el(
        "span",
        "status " +
          (step.status === "confirmed"
            ? "error"
            : step.status === "excluded"
              ? "good"
              : "neutral"),
        conclusionLabel(step.status),
      ),
    );
    card.append(
      top,
      el("p", "small-note", `关联假设：${step.hypothesis} · ${step.risk_level}`),
    );
    if (step.last_value) {
      card.append(el("p", "small-note", "最近读数：" + step.last_value));
    }
    const fillBtn = el("button", "text-button", "回填此检查项 ↓");
    fillBtn.type = "button";
    fillBtn.addEventListener("click", () => {
      $("#check-step-title").value = step.step_title;
      $("#check-hypothesis").value = step.hypothesis;
      $("#check-measured-value").focus();
    });
    card.append(fillBtn);
    recList.append(card);
  });

  const hist = $("#checks-history-list");
  hist.replaceChildren();
  if (!data.completed_checks.length) {
    hist.append(el("p", "small-note", "尚无已回填的检查结论。"));
    return;
  }
  data.completed_checks
    .slice()
    .reverse()
    .forEach((chk) => {
      const row = el("div", "mini-timeline-item");
      const valText = chk.measured_value
        ? ` · 实测：${chk.measured_value}${chk.unit ? " " + chk.unit : ""}`
        : "";
      row.append(
        el(
          "strong",
          null,
          `[${conclusionLabel(chk.conclusion)}] ${chk.step_title}`,
        ),
        el(
          "p",
          "small-note",
          `${formatTime(chk.created_at)}${chk.operator_name ? " · " + chk.operator_name : ""}${valText}${chk.note ? " · " + chk.note : ""}`,
        ),
      );
      hist.append(row);
    });
}
function renderData() {
  const d = state.data;
  if (!d) return;
  if (!d.orders.some((x) => x.id === state.orderId) && d.orders.length) {
    state.orderId = d.orders[0].id;
  }
  const order = activeOrder();
  if (!d.devices.some((x) => x.id === state.deviceId)) {
    state.deviceId = order ? order.device : d.devices[0]?.id || "RB-014";
  }
  const device = activeDevice();
  const orderId = order?.id || "WO-DEMO-014";
  const orderSwitched = order && state.lastSyncedOrderId !== order.id;

  // Top asset bar & order switcher
  if (device) {
    $("#asset-icon").textContent = (device.id || "R").slice(0, 1).toUpperCase();
    $("#asset-device-id").textContent = device.id;
    $("#asset-device-name").textContent = device.name;
    $("#asset-device-meta").textContent =
      `${device.line} · ${device.controller} · ${device.firmware}`;
    $("#asset-device-status").textContent = device.status;
    $("#asset-device-status").className = "status " + statusTone(device.status);
  }
  const orderSelect = $("#active-order-select");
  orderSelect.replaceChildren();
  d.orders.forEach((o) => {
    const opt = el(
      "option",
      null,
      `${o.id} (${o.device} · ${o.status})`,
    );
    opt.value = o.id;
    orderSelect.append(opt);
  });
  if (order) {
    orderSelect.value = order.id;
    $("#asset-order-priority").textContent = order.priority || "P1-一般";
    $("#asset-order-priority").className =
      "priority-pill " + priorityClass(order.priority);
    $("#asset-order-status").textContent = order.status;
    $("#asset-order-status").className = "status " + statusTone(order.status);
  }

  const obs = d.observations.filter((x) => x.order_id === orderId);
  const evidence = d.evidence.filter(
    (x) => x.order_id === orderId && x.confirmed,
  );
  const safetyLogs = (d.safety_checks || []).filter(
    (x) => x.order_id === orderId,
  );
  const handoffLogs = (d.handoff_logs || []).filter(
    (x) => x.order_id === orderId,
  );
  const openOrders = d.orders.filter((x) => x.status !== "已关闭");
  const p0Orders = openOrders.filter((x) =>
    (x.priority || "").startsWith("P0"),
  );

  // Overview metrics & create-order device select
  $("#metric-devices").textContent = d.devices.length;
  $("#metric-open-orders").textContent = openOrders.length;
  $("#metric-p0-note").textContent = p0Orders.length
    ? `其中 ${p0Orders.length} 单为 P0 停线故障`
    : "当前无 P0 停线工单";
  $("#metric-observations").textContent = obs.length;
  $("#metric-evidence").textContent = evidence.length;
  const dash = d.dashboard;
  if (dash && $("#kpi-mttr")) {
    $("#kpi-mttr").textContent =
      dash.avg_mttr_minutes !== null && dash.avg_mttr_minutes !== undefined
        ? `${dash.avg_mttr_minutes} 分钟`
        : "暂无闭环数据";
    $("#kpi-closed-note").textContent =
      `已关闭 ${dash.closed_orders} 单 · 复发 ${dash.reopen_count} 单`;
    $("#kpi-overdue-pm").textContent = String(dash.overdue_pm_count);
    $("#kpi-overdue-pm").className = dash.overdue_pm_count > 0 ? "kpi-alert" : "";
    $("#kpi-low-stock").textContent = String(dash.low_stock_count);
    $("#kpi-low-stock").className = dash.low_stock_count > 0 ? "kpi-alert" : "";
    $("#kpi-down-devices").textContent = String(dash.down_devices);
    $("#kpi-down-devices").className = dash.down_devices > 0 ? "kpi-alert" : "";
  }
  const pmDevSel = $("#pm-device");
  if (pmDevSel) {
    const prev = pmDevSel.value;
    pmDevSel.replaceChildren();
    d.devices.forEach((dev) => {
      const opt = el("option", null, `${dev.id} · ${dev.name}`);
      opt.value = dev.id;
      pmDevSel.append(opt);
    });
    if (prev && d.devices.some((x) => x.id === prev)) pmDevSel.value = prev;
  }

  const newOrderDevice = $("#new-order-device");
  const prevDevVal = newOrderDevice.value;
  newOrderDevice.replaceChildren();
  d.devices.forEach((dev) => {
    const opt = el("option", null, `${dev.id} · ${dev.name} (${dev.line})`);
    opt.value = dev.id;
    newOrderDevice.append(opt);
  });
  if (prevDevVal && d.devices.some((x) => x.id === prevDevVal)) {
    newOrderDevice.value = prevDevVal;
  } else if (device) {
    newOrderDevice.value = device.id;
  }

  // Overview orders queue with filter
  const filterStatus = $("#order-filter-status").value;
  const overview = $("#overview-orders");
  overview.replaceChildren();
  const filteredOrders = filterStatus
    ? d.orders.filter((x) => x.status === filterStatus)
    : d.orders;
  if (!filteredOrders.length) {
    overview.append(el("p", "empty-copy", "当前筛选条件下暂无维修工单。"));
  }
  filteredOrders.forEach((x) => {
    const row = el(
      "div",
      "order-row" + (x.id === orderId ? " active-order-row" : ""),
    );
    const detail = el("div");
    const titleLine = el("div", "order-title-line");
    titleLine.append(
      el("span", "priority-pill " + priorityClass(x.priority), x.priority || "P1-一般"),
      el("strong", null, `${x.id} · ${x.device}`),
    );
    if (x.alarm_code) {
      titleLine.append(el("code", "alarm-chip", x.alarm_code));
    }
    const metaText = [
      `负责人：${x.assignee}`,
      x.safety_passed ? "LOTO 已签认" : "待安全签认",
      x.downtime_minutes !== null && x.downtime_minutes !== undefined
        ? `停机 ${x.downtime_minutes} 分钟`
        : "",
      x.reopened_from ? `复发自 ${x.reopened_from}` : "",
    ]
      .filter(Boolean)
      .join(" · ");
    detail.append(titleLine, el("p", null, x.description), el("small", "order-meta-line", metaText));
    const badge = el("span", "status " + statusTone(x.status), x.status);
    const actions = el("div", "order-row-actions");
    if (x.status === "待排查" || x.status === "待复核") {
      const acceptBtn = el("button", "button button-light compact-btn", "接单");
      acceptBtn.addEventListener("click", async () => {
        try {
          await jsonPost("/api/orders/" + encodeURIComponent(x.id) + "/accept", {
            assignee: x.assignee === "待分派" ? "现场维修员" : x.assignee,
            note: "从工作概览队列接单响应",
          });
          state.orderId = x.id;
          state.deviceId = x.device;
          await refresh();
          toast(`已接单 ${x.id}，状态变更为处理中`);
        } catch (e) {
          toast(e.message, true);
        }
      });
      actions.append(acceptBtn);
    }
    const button = el("button", "text-button", "进入排障 →");
    button.addEventListener("click", () => {
      switchOrder(x.id);
      selectView("diagnosis");
    });
    actions.append(button);
    row.append(detail, badge, actions);
    overview.append(row);
  });

  // Diagnosis view sync
  if (order) {
    if (orderSwitched) {
      $("#fault-description").value = order.description;
      $("#close-actual-cause").value = order.actual_cause || "";
      $("#close-repair-actions").value = order.repair_actions || "";
      $("#close-verification-note").value = order.verification_note || "";
      $("#close-verified-by").value = order.verified_by || "设备工程师";
      $("#close-loto-removed").checked = order.status === "已关闭";
      state.lastSyncedOrderId = order.id;
    }
    $("#diag-order-status").textContent = order.status;
    $("#diag-order-status").className = "status " + statusTone(order.status);
    $("#loto-status-badge").textContent = order.safety_passed
      ? "安全前检已通过"
      : "待安全签认";
    $("#loto-status-badge").className =
      "status " + (order.safety_passed ? "good" : "pending");
  }
  const safetyList = $("#safety-checks-list");
  safetyList.replaceChildren();
  if (!safetyLogs.length) {
    safetyList.append(
      el("p", "small-note", "本工单尚无 LOTO / 作业前安全签认记录。"),
    );
  }
  safetyLogs.forEach((s) => {
    const item = el("div", "mini-timeline-item");
    const extra = [
      s.lock_tag_no ? "锁具：" + s.lock_tag_no : "",
      s.live_work_permit ? "许可：" + s.live_work_permit : "",
      s.note || "",
    ]
      .filter(Boolean)
      .join(" · ");
    item.append(
      el(
        "strong",
        null,
        `✓ ${workTypeLabel(s.work_type)} · 签认人：${s.operator_name}`,
      ),
      el("p", "small-note", `${formatTime(s.created_at)}${extra ? " · " + extra : ""}`),
    );
    safetyList.append(item);
  });

  const list = $("#observations-list");
  list.replaceChildren();
  if (!obs.length)
    list.append(
      el("p", "empty-copy", "还没有现场记录。保存的记录会在刷新后保留。"),
    );
  obs.forEach((x) => {
    const item = el("div", "timeline-entry");
    item.append(
      el("small", null, formatTime(x.created_at)),
      el("p", null, x.text),
    );
    list.append(item);
  });

  // Devices page
  const devList = $("#devices-list");
  devList.replaceChildren();
  d.devices.forEach((dev) => {
    const card = el(
      "button",
      "device-card" + (device && dev.id === device.id ? " active" : ""),
    );
    card.type = "button";
    const head = el("div", "device-card-head");
    head.append(
      el("strong", null, dev.id),
      el("span", "status " + statusTone(dev.status), dev.status),
    );
    card.append(
      head,
      el("p", null, dev.name),
      el("small", null, `${dev.line} · ${dev.controller}`),
    );
    card.addEventListener("click", () => {
      state.deviceId = dev.id;
      renderData();
    });
    devList.append(card);
  });
  if (device) {
    $("#device-detail-title").textContent = `${device.id} · ${device.name}`;
    $("#device-detail-tag").textContent = device.synthetic
      ? "演示资产"
      : "工厂登记资产";
    const dl = $("#device-detail-fields");
    dl.replaceChildren();
    [
      ["资产编号", device.id],
      ["设备名称", device.name],
      ["品牌 / 机型", `${device.brand || "通用"} / ${device.model || "generic-six-axis"}`],
      ["控制器 / 软件", `${device.controller} / ${device.firmware}`],
      ["安装位置", device.line],
      ["运行与隔离状态", device.status],
      ["累计运行小时", `${Number(device.runtime_hours || 0).toFixed(1)} h`],
      [
        "资料适用性",
        device.synthetic
          ? "合成示例，未绑定真实厂家手册"
          : "已登记资产，可按机型匹配资料",
      ],
    ].forEach(([k, v]) => {
      dl.append(el("dt", null, k), el("dd", null, v));
    });
    $("#device-status-select").value = device.status;
  }

  // Handoff & closure page
  if (order) {
    const isClosed = order.status === "已关闭";
    $("#handoff-order-title").textContent = `${order.id} · 工单闭环与交接`;
    $("#order-status").textContent = order.status;
    $("#order-status").className = "status " + statusTone(order.status);

    // Lifecycle stepper
    const bar = $("#order-lifecycle-bar");
    bar.replaceChildren();
    const stepMap = {
      待排查: 0,
      处理中: 1,
      待复核: 2,
      已关闭: 3,
    };
    const currentIdx = stepMap[order.status] ?? 0;
    [
      ["01", "报修待排查"],
      ["02", "接单处理中"],
      ["03", "交接 / 待验收"],
      ["04", "试机验收关闭"],
    ].forEach(([num, label], i) => {
      const node = el(
        "div",
        "lifecycle-step" +
          (i < currentIdx ? " done" : i === currentIdx ? " current" : ""),
      );
      node.append(el("b", null, num), el("span", null, label));
      bar.append(node);
    });

    $("#accept-order-btn").hidden = isClosed || order.status === "处理中";
    $("#save-handoff").disabled = isClosed;
    $("#assignee").disabled = isClosed;
    $("#handoff-note").readOnly = isClosed;
    $("#close-order-btn").disabled = isClosed;
    $("#reopen-order-panel").hidden = !isClosed;
    $("#close-loto-hint").textContent = order.safety_passed
      ? "✓ 本工单已完成作业前 LOTO 安全签认。请核对实际根因、措施及撤锁清场后提交闭环。"
      : "⚠ 尚未完成作业前 LOTO 安全签认：提交闭环前请先前往“排障工作台”完成安全前检。";

    $("#close-order-status").textContent = isClosed
      ? `工单已于 ${formatTime(order.closed_at)} 由 ${order.closed_by || "验收人"} 验收关闭 · 停机 ${order.downtime_minutes ?? "-"} 分钟。`
      : order.verification_result === "fail"
        ? `上次试机未通过（${order.verification_note}），已退回处理中。`
        : "";
  }

  const summary = $("#handoff-summary");
  summary.replaceChildren();
  [
    ["设备", device ? `${device.id} · ${device.controller}` : order?.device || "-"],
    ["优先级 / 报警码", `${order?.priority || "P1-一般"} / ${order?.alarm_code || "无"}`],
    ["LOTO 安全签认", order?.safety_passed ? "已通过" : "未签认"],
    ["已记录观察 / 检查", `${obs.length} 项观察 · ${order?.checks_count || 0} 项检查`],
    ["已确认影像", evidence.length + " 份"],
    [
      "累计停机耗时",
      order?.downtime_minutes !== null && order?.downtime_minutes !== undefined
        ? `${order.downtime_minutes} 分钟`
        : "未计时",
    ],
    ["当前负责人", order?.assignee || "-"],
  ].forEach(([k, v]) => {
    const row = el("div", "summary-line");
    row.append(el("span", null, k), el("strong", null, v));
    summary.append(row);
  });

  const linked = $("#linked-evidence");
  linked.replaceChildren();
  if (!evidence.length)
    linked.append(
      el("p", "empty-copy", "尚未关联影像。请在视觉取证页核对后提交。"),
    );
  evidence.forEach((x) => {
    const c = el("div", "evidence-card");
    const img = el("img");
    img.src = x.payload.image_url;
    img.alt = "已确认的视觉证据";
    const detail = el("div");
    const engineLabel =
      x.payload.mode === "industrial_fusion"
        ? "工业融合 (PatchCore+SSIM+VLM)"
        : x.payload.mode === "patchcore_ssim"
          ? "PatchCore+ORB/SSIM"
          : "机械故障视觉";
    detail.append(
      el(
        "strong",
        null,
        x.payload.mode === "illustrative"
          ? "固定演示标注 · 合成影像"
          : x.payload.synthetic
            ? `${engineLabel} · 合成示意图`
            : x.payload.capture?.source === "video"
              ? `${engineLabel} · 视频关键帧 (${x.payload.capture.timestamp_label || ""})`
              : x.payload.capture?.source === "camera"
                ? `${engineLabel} · 摄像头采集`
                : `${engineLabel} · 上传图片`,
      ),
      el("p", null, x.payload.review_note || x.payload.frame_summary || "未补充文字观察"),
      el("p", null, formatTime(x.created_at)),
    );
    if (x.payload.capture?.source === "camera") {
      detail.append(
        el(
          "p",
          null,
          "采集设备：" + (x.payload.capture.device_label || "摄像头"),
        ),
        el("p", null, "拍摄时间：" + formatTime(x.payload.capture.captured_at)),
      );
    }
    c.append(img, detail);
    linked.append(c);
  });

  const h = d.handoffs.find((x) => x.order_id === orderId);
  $("#handoff-status").textContent = h
    ? `最近交接给 ${h.assignee} · ${formatTime(h.created_at)}（共 ${Math.max(1, handoffLogs.length)} 次交接）。`
    : "";
  const hhList = $("#handoff-history-list");
  hhList.replaceChildren();
  if (handoffLogs.length) {
    handoffLogs.forEach((item) => {
      const box = el("div", "mini-timeline-item");
      const meta = [
        formatTime(item.created_at),
        item.shift || "",
        item.from_assignee ? `${item.from_assignee} → ${item.to_assignee}` : `交接给 ${item.to_assignee}`,
      ]
        .filter(Boolean)
        .join(" · ");
      const details = [
        item.completed_work ? `已完成：${item.completed_work}` : "",
        item.pending_items ? `待跟进：${item.pending_items}` : "",
        item.note ? `说明：${item.note}` : "",
      ]
        .filter(Boolean)
        .join("；");
      box.append(el("strong", null, meta), el("p", "small-note", details || "无补充说明"));
      hhList.append(box);
    });
  }

  if (state.view === "diagnosis") loadChecklist();
  if (state.view === "handoff") loadOrderParts();
  if (state.view === "operations") loadOperations();
}
function switchOrder(newOrderId) {
  if (!newOrderId || newOrderId === state.orderId) return;
  state.orderId = newOrderId;
  const order = activeOrder();
  if (order) state.deviceId = order.device;
  state.lastSyncedOrderId = null;
  renderData();
  agentWorkbench.resetForOrder();
  toast("已切换当前工单为 " + newOrderId);
}
$("#threshold").addEventListener(
  "input",
  () =>
    ($("#threshold-value").value = Number($("#threshold").value).toFixed(2)),
);
function renderCaptureDetails(capture) {
  const details = $("#capture-details");
  details.hidden = capture?.source !== "camera";
  details.textContent =
    capture?.source === "camera"
      ? "采集设备：" +
        (capture.device_label || "摄像头") +
        " · 拍摄时间：" +
        formatTime(capture.captured_at) +
        " · 已结束摄像头预览"
      : "";
}
let localImageURL = null;
let localVideoURL = null;
function imageError(message) {
  toast(message, true);
}
function isVideoFile(file) {
  if (!file) return false;
  if (file.type && file.type.startsWith("video/")) return true;
  return /\.(mp4|webm|mov|avi|mkv|m4v)$/i.test(file.name || "");
}
function closeVideoMode(keepReport = false) {
  if (localVideoURL) {
    URL.revokeObjectURL(localVideoURL);
    localVideoURL = null;
  }
  state.videoFile = null;
  const videoEl = $("#uploaded-video");
  if (videoEl) {
    videoEl.pause();
    videoEl.removeAttribute("src");
    videoEl.load();
  }
  if ($("#video-panel")) $("#video-panel").hidden = true;
  if (!keepReport) {
    state.videoReport = null;
    state.activeVideoFrame = -1;
    if ($("#video-report-panel")) $("#video-report-panel").hidden = true;
  }
  if (!state.cameraOpen) {
    $("#image-source").hidden = false;
    $("#drop-zone").hidden = false;
  }
  if (state.data) renderModel();
}
function useVideoFile(file) {
  if (state.busy) return false;
  if (!isVideoFile(file)) {
    return imageError("请选择 MP4、WebM、MOV、AVI 或 MKV 格式的设备视频");
  }
  if (file.size > 50 * 1024 * 1024) {
    return imageError("上传视频不能超过 50 MB");
  }
  closeCamera();
  closeVideoMode(false);
  localVideoURL = URL.createObjectURL(file);
  state.videoFile = file;
  state.file = null;
  state.capture = null;
  const videoEl = $("#uploaded-video");
  videoEl.src = localVideoURL;
  $("#video-filename").textContent = file.name;
  $("#video-meta").textContent = `${(file.size / (1024 * 1024)).toFixed(1)} MB · 待分析`;
  $("#video-meta").className = "status neutral";
  $("#video-panel").hidden = false;
  $("#image-source").textContent = "视频分析模式";
  $("#image-source").className = "status neutral";
  $("#drop-zone").hidden = true;
  if (state.data) renderModel();
  toast("故障视频已载入；点击“识别视频中的机械故障”开始抽帧分析");
  return true;
}
async function useFile(file, capture = { source: "upload" }) {
  if (state.busy) return false;
  if (!["image/png", "image/jpeg", "image/webp"].includes(file.type))
    return imageError("请选择 JPG、PNG 或 WebP 图片");
  if (file.size > 10 * 1024 * 1024) return imageError("图片不能超过 10 MB");
  const tempURL = URL.createObjectURL(file);
  const probe = new Image();
  try {
    await new Promise((resolve, reject) => {
      probe.onload = resolve;
      probe.onerror = reject;
      probe.src = tempURL;
    });
    if (probe.naturalWidth * probe.naturalHeight > 20_000_000)
      throw new Error("图片像素不能超过 2000 万，请缩小后上传");
  } catch (e) {
    URL.revokeObjectURL(tempURL);
    return imageError(e.message || "图片无法读取，请更换文件");
  }
  if (localImageURL) URL.revokeObjectURL(localImageURL);
  localImageURL = tempURL;
  closeCamera();
  closeVideoMode(false);
  state.file = file;
  state.capture = capture;
  renderCaptureDetails(capture);
  updateCameraControls();
  state.result = null;
  state.selected = -1;
  $("#evidence-image").src = tempURL;
  $("#evidence-image").alt =
    (capture.source === "camera" ? "摄像头拍摄照片：" : "上传的现场图片：") +
    file.name;
  $("#image-source").textContent =
    capture.source === "camera"
      ? "摄像头拍摄 · 尚未检测"
      : "本机图片 · 尚未检测";
  $("#image-source").className = "status neutral";
  $("#image-name").textContent = file.name;
  $("#image-size").textContent =
    probe.naturalWidth + " × " + probe.naturalHeight;
  $("#review-confirm").checked = false;
  $("#evidence-status").textContent = "";
  $("#review-note").value = "";
  renderResult();
  toast(
    capture.source === "camera"
      ? "拍摄成功，照片已载入工作台"
      : "图片已载入；点击“运行工业融合异常检测”生成异常热力图与故障定位",
  );
  return true;
}
$("#image-upload").addEventListener("change", (e) => {
  if (e.target.files[0]) useFile(e.target.files[0]);
  e.target.value = "";
});
$("#video-upload")?.addEventListener("change", (e) => {
  if (e.target.files[0]) useVideoFile(e.target.files[0]);
  e.target.value = "";
});
$("#close-video")?.addEventListener("click", () => {
  closeVideoMode(false);
  adjustImage();
});
const dropZone = $("#drop-zone");
["dragenter", "dragover"].forEach((name) =>
  dropZone.addEventListener(name, (e) => {
    e.preventDefault();
    dropZone.classList.add("drag-over");
  }),
);
["dragleave", "drop"].forEach((name) =>
  dropZone.addEventListener(name, (e) => {
    e.preventDefault();
    dropZone.classList.remove("drag-over");
  }),
);
dropZone.addEventListener("drop", (e) => {
  const dropped = e.dataTransfer.files[0];
  if (!dropped) return;
  if (isVideoFile(dropped)) useVideoFile(dropped);
  else useFile(dropped);
});
function setBusy(
  value,
  label = "正在执行视觉识别",
  hint = "请稍候，分析完成后自动显示定位框",
) {
  state.busy = value;
  $("#loading-overlay strong").textContent = label;
  $("#loading-overlay>span").textContent = hint;
  $("#loading-overlay").hidden = !value;
  $("#load-demo").disabled = value;
  $("#image-upload").disabled = value;
  if ($("#video-upload")) $("#video-upload").disabled = value;
  $("#threshold").disabled = value;
  $("#attach-evidence").disabled = value;
  renderModel();
  updateCameraControls();
}
function renderAnnotations() {
  const list = $("#annotations-list");
  if (!list) return;
  const anns = state.annotations || [];
  $("#annotation-count").textContent = anns.length + " 个人工框";
  $("#save-annotation").disabled = !state.result?.id || !state.draftBbox;
  $("#draw-bbox-readout").textContent = state.draftBbox
    ? `已框选 [${state.draftBbox.map((v) => v.toFixed(2)).join(", ")}]`
    : state.drawMode
      ? "请在上方原图按住拖拽画框"
      : "尚未框选区域";
  list.replaceChildren();
  if (!anns.length) {
    list.append(el("p", "small-note", "当前照片尚无人工工业缺陷标框。"));
    return;
  }
  anns.forEach((ann) => {
    const item = el("div", "mini-timeline-item annotation-row");
    const info = el("div");
    info.append(
      el(
        "strong",
        null,
        `[${ann.severity || "中"}] ${ann.label_zh || ann.label}`,
      ),
      el(
        "p",
        "small-note",
        `${ann.note || "无补充描述"} · 坐标 [${ann.bbox.map((v) => Number(v).toFixed(2)).join(", ")}]`,
      ),
    );
    const delBtn = el("button", "text-button", "删除");
    delBtn.type = "button";
    delBtn.addEventListener("click", async () => {
      try {
        const res = await api(
          `/api/vision/evidence/${encodeURIComponent(state.result.id)}/annotations/${encodeURIComponent(ann.id)}`,
          { method: "DELETE" },
        );
        state.annotations = res.annotations || [];
        renderResult();
        loadDatasetSummary();
        await refresh();
        toast("已删除该人工缺陷标框");
      } catch (e) {
        toast(e.message, true);
      }
    });
    item.append(info, delBtn);
    list.append(item);
  });
}
async function loadDatasetSummary() {
  const textEl = $("#dataset-summary-text");
  if (!textEl) return;
  try {
    const s = await api("/api/vision/dataset/summary");
    textEl.textContent =
      `已沉淀真实工业标框图 ${s.real_annotated_images} 张 / ${s.total_real_boxes} 个缺陷框` +
      `（已自动排除合成图 ${s.excluded_synthetic_images} 张；建议 ≥${s.recommended_min_images} 张进行正式微调）`;
  } catch {
    textEl.textContent = "等待登录后查看工业样本统计";
  }
}
function severityClass(sev) {
  if (sev === "紧急") return "sev-urgent";
  if (sev === "高") return "sev-high";
  if (sev === "中") return "sev-medium";
  if (sev === "低") return "sev-low";
  return "";
}
function renderResult() {
  const r = state.result;
  $("#detection-overlay").replaceChildren();
  $("#detection-results").replaceChildren();
  $("#detection-empty").hidden = !!r;
  $("#detection-results").hidden = !r;
  $("#detection-count").textContent = r ? r.detections.length : 0;
  $("#detection-timing").textContent = r
    ? r.mode === "illustrative"
      ? "固定演示标注"
      : r.mode === "mechanical_vlm"
        ? `${r.elapsed_ms} ms · 机械故障 AI · 阈值 ${r.threshold}`
        : r.elapsed_ms + " ms · CPU · 阈值 " + r.threshold
    : "尚未检测";
  const summaryBanner = $("#detection-summary-banner");
  if (summaryBanner) {
    if (r && (r.frame_summary || r.safety_concern || r.visibility_warning)) {
      summaryBanner.hidden = false;
      summaryBanner.className = r.safety_concern
        ? "ai-warning fault-urgent-banner"
        : r.detections.length > 0
          ? "ai-warning"
          : "ai-meta-box";
      summaryBanner.textContent =
        (r.safety_concern ? "⚠ 检测到紧急/高危机械安全隐患：" : "") +
        (r.frame_summary || "") +
        (r.visibility_warning ? `（画面提示：${r.visibility_warning}）` : "");
    } else {
      summaryBanner.hidden = true;
      summaryBanner.textContent = "";
    }
  }
  (state.annotations || []).forEach((ann) => {
    const [x1, y1, x2, y2] = ann.bbox;
    const mark = el("div", "detection-box manual-box");
    mark.style.left = x1 * 100 + "%";
    mark.style.top = y1 * 100 + "%";
    mark.style.width = (x2 - x1) * 100 + "%";
    mark.style.height = (y2 - y1) * 100 + "%";
    mark.append(el("span", null, `人工 · ${ann.label_zh || ann.label}`));
    $("#detection-overlay").append(mark);
  });
  renderAnnotations();
  if (!r) {
    $("#result-notice").textContent =
      "视觉识别仅负责肉眼可见异常，内部故障与根因仍须结合现场实测核对。";
    return;
  }
  $("#result-notice").textContent = r.notice;
  if (!r.detections.length) {
    $("#detection-results").append(
      el(
        "p",
        "empty-copy",
        r.mode === "mechanical_vlm"
          ? "当前画面未检出明显可见机械故障（已自动过滤人物/无关背景）。如怀疑内部或隐蔽故障，请结合示教器报警、PLC 信号与现场实测排查。"
          : "本次未检出当前模型支持的目标。请勿据此判断设备正常；可在下方开启手工标框记录缺陷或切换机械故障 AI 识别。",
      ),
    );
    return;
  }
  r.detections.forEach((box, i) => {
    const [x1, y1, x2, y2] = box.bbox;
    const sevCls = severityClass(box.severity);
    const mark = el(
      "div",
      "detection-box" +
        (sevCls ? " " + sevCls : "") +
        (i === state.selected ? " selected" : ""),
    );
    mark.style.left = x1 * 100 + "%";
    mark.style.top = y1 * 100 + "%";
    mark.style.width = (x2 - x1) * 100 + "%";
    mark.style.height = (y2 - y1) * 100 + "%";
    const displayLabel = box.label_zh || box.label;
    mark.append(
      el(
        "span",
        null,
        (box.severity && box.is_industrial ? `[${box.severity}] ` : "") +
          displayLabel +
          (box.score === null ? "" : " " + Math.round(box.score * 100) + "%"),
      ),
    );
    $("#detection-overlay").append(mark);
    const row = el(
      "button",
      "detection-item" +
        (sevCls ? " " + sevCls : "") +
        (i === state.selected ? " selected" : ""),
    );
    row.type = "button";
    const titleWrap = el("div", "detection-item-main");
    titleWrap.append(
      el(
        "strong",
        null,
        box.is_industrial && box.severity
          ? `${displayLabel}（${box.severity}）`
          : displayLabel,
      ),
    );
    const detailBits = [
      box.location ? `部位：${box.location}` : "",
      box.description || "",
    ].filter(Boolean);
    if (detailBits.length) {
      titleWrap.append(el("p", "small-note", detailBits.join(" · ")));
    }
    if (box.advice) {
      titleWrap.append(el("p", "detection-advice", `建议：${box.advice}`));
    }
    row.append(
      el("span", null, String(i + 1).padStart(2, "0")),
      titleWrap,
      el(
        "small",
        null,
        box.score === null ? "演示框" : Number(box.score).toFixed(3),
      ),
    );
    row.addEventListener("click", () => {
      state.selected = i;
      renderResult();
    });
    $("#detection-results").append(row);
  });
}
function syncHeatmapOverlay() {
  const heatImg = $("#heatmap-image");
  const toggleWrap = $("#heatmap-toggle-wrap");
  const toggleInput = $("#toggle-heatmap");
  if (!heatImg || !toggleWrap || !toggleInput) return;
  const url = state.result?.heatmap_url;
  if (!url) {
    toggleWrap.hidden = true;
    heatImg.hidden = true;
    heatImg.removeAttribute("src");
    return;
  }
  toggleWrap.hidden = false;
  if (heatImg.getAttribute("src") !== url) {
    heatImg.src = url;
  }
  heatImg.hidden = !toggleInput.checked;
}
$("#toggle-heatmap")?.addEventListener("change", syncHeatmapOverlay);

function renderAnomalyMetrics(r) {
  const bar = $("#anomaly-metrics-bar");
  if (!bar) return;
  if (!r || (r.anomaly_score === undefined && r.patchcore_score === undefined)) {
    bar.hidden = true;
    bar.replaceChildren();
    return;
  }
  bar.hidden = false;
  bar.replaceChildren();
  const score = Number(r.anomaly_score ?? 0);
  const pc = Number(r.patchcore_score ?? 0);
  const items = [
    [
      "综合异常分",
      score.toFixed(2),
      score >= 0.65 ? "error" : score >= 0.4 ? "pending" : "good",
    ],
    ["PatchCore 特征分", pc.toFixed(2), pc >= 0.6 ? "pending" : "neutral"],
    [
      "ORB/SSIM 结构相似度",
      r.ssim_score !== null && r.ssim_score !== undefined
        ? `${Number(r.ssim_score).toFixed(3)}${r.aligned ? " · 已配准" : ""}`
        : "无基准自检",
      r.ssim_score !== null && r.ssim_score !== undefined ? "good" : "neutral",
    ],
    [
      "正常基准库",
      r.baseline_count > 0 ? `${r.baseline_count} 张记忆库` : "0 张（建议录入）",
      r.baseline_count > 0 ? "good" : "pending",
    ],
  ];
  items.forEach(([label, value, tone]) => {
    const chip = el("div", "anomaly-metric-chip");
    chip.append(el("small", null, label), el("span", "status " + tone, value));
    bar.append(chip);
  });
}

async function showResult(result, { skipRefresh = false } = {}) {
  state.result = result;
  state.annotations = result.manual_annotations || [];
  state.draftBbox = null;
  if ($("#draw-preview-box")) $("#draw-preview-box").hidden = true;
  renderCaptureDetails(result.capture);
  state.selected = 0;
  $("#drop-zone").hidden = false;
  $("#image-source").hidden = false;
  $("#evidence-image").src = result.image_url;
  const isVideo = result.capture?.source === "video";
  const engineText =
    result.mode === "illustrative"
      ? "固定演示标注"
      : result.mode === "industrial_fusion"
        ? "PatchCore+SSIM+VLM 融合"
        : result.mode === "patchcore_ssim"
          ? "PatchCore+ORB/SSIM 本地"
          : "机械故障视觉分析";
  $("#evidence-image").alt = result.synthetic
    ? `合成机器人示意图；${engineText}`
    : isVideo
      ? `视频关键帧 ${result.capture.timestamp_label || ""} ${engineText}`
      : result.capture?.source === "camera"
        ? `摄像头照片的${engineText}`
        : `上传图片的${engineText}`;
  $("#image-source").textContent =
    result.mode === "illustrative"
      ? "合成影像 · 固定演示标注"
      : isVideo
        ? `视频关键帧 ${result.capture.timestamp_label || ""} · ${engineText}`
        : result.synthetic
          ? `合成示意图 · ${engineText}`
          : result.capture?.source === "camera"
            ? `摄像头采集 · ${engineText}`
            : `本机影像 · ${engineText}`;
  $("#image-source").className =
    "status " +
    (result.safety_concern ? "error" : result.synthetic ? "pending" : "good");
  $("#image-name").textContent = result.synthetic
    ? "robot-demo.png"
    : isVideo
      ? `${result.capture.device_label || "故障视频"} @ ${result.capture.timestamp_label || ""}`
      : state.file
        ? state.file.name
        : "检测图片";
  $("#image-size").textContent = result.width + " × " + result.height;
  $("#review-confirm").checked = false;
  $("#evidence-status").textContent = "";
  syncHeatmapOverlay();
  renderAnomalyMetrics(result);
  renderResult();
  loadDatasetSummary();
  if (!skipRefresh) await refresh();
}
function renderOpticalFlowChart(flow) {
  const box = $("#video-flow-box");
  if (!box) return;
  if (!flow || !flow.available || !(flow.series || []).length) {
    box.hidden = true;
    box.replaceChildren();
    return;
  }
  box.hidden = false;
  box.replaceChildren();
  const head = el("div", "video-flow-head");
  const tone =
    flow.vibration_level === "运动平稳"
      ? "good"
      : flow.vibration_level.includes("明显")
        ? "error"
        : "pending";
  head.append(
    el("strong", null, "OpenCV Farneback 稠密光流 · 机械振动能量曲线"),
    el("span", "status " + tone, flow.vibration_level),
  );
  const stats = el(
    "p",
    "small-note",
    `平均运动 ${flow.avg_flow} px/帧 · 峰值 ${flow.max_peak_flow} px/帧 · ` +
      `高频振动占比 ${Math.round((flow.hf_vibration_ratio || 0) * 100)}%` +
      (flow.dominant_hz ? ` · 主频约 ${flow.dominant_hz} Hz` : "") +
      ` · 方向反转 ${flow.direction_reversals || 0} 次`,
  );

  const series = flow.series;
  const W = 560;
  const H = 110;
  const pad = 12;
  const maxY = Math.max(2.0, ...series.map((p) => Number(p.peak_flow || 0)));
  const ptsPeak = series.map((p, i) => {
    const x = pad + (i / Math.max(1, series.length - 1)) * (W - pad * 2);
    const y = H - pad - (Number(p.peak_flow || 0) / maxY) * (H - pad * 2);
    return `${x.toFixed(1)},${y.toFixed(1)}`;
  });
  const ptsMean = series.map((p, i) => {
    const x = pad + (i / Math.max(1, series.length - 1)) * (W - pad * 2);
    const y = H - pad - (Number(p.mean_flow || 0) / maxY) * (H - pad * 2);
    return `${x.toFixed(1)},${y.toFixed(1)}`;
  });
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  svg.setAttribute("class", "flow-svg");
  const area = document.createElementNS(ns, "polygon");
  area.setAttribute(
    "points",
    `${pad},${H - pad} ${ptsPeak.join(" ")} ${W - pad},${H - pad}`,
  );
  area.setAttribute("fill", "rgba(18, 104, 120, 0.14)");
  const peakLine = document.createElementNS(ns, "polyline");
  peakLine.setAttribute("points", ptsPeak.join(" "));
  peakLine.setAttribute("fill", "none");
  peakLine.setAttribute("stroke", "#d95f2b");
  peakLine.setAttribute("stroke-width", "2");
  const meanLine = document.createElementNS(ns, "polyline");
  meanLine.setAttribute("points", ptsMean.join(" "));
  meanLine.setAttribute("fill", "none");
  meanLine.setAttribute("stroke", "#126878");
  meanLine.setAttribute("stroke-width", "1.6");
  svg.append(area, meanLine, peakLine);

  const legend = el(
    "div",
    "flow-legend",
    "橙线：95% 峰值运动/冲击幅值 · 青线：整帧平均光流幅值（时间范围 " +
      `${series[0].timestamp_label} ~ ${series[series.length - 1].timestamp_label}）`,
  );
  box.append(head, stats, svg, legend);
}
function renderVideoReport() {
  const report = state.videoReport;
  const panel = $("#video-report-panel");
  if (!panel) return;
  if (!report) {
    panel.hidden = true;
    return;
  }
  panel.hidden = false;
  $("#video-fault-count").textContent = String(report.total_detections || 0);
  const badge = $("#video-severity-badge");
  badge.textContent = report.has_fault
    ? `最高风险：${report.highest_severity}`
    : "未见明显机械故障";
  badge.className =
    "status " +
    (report.safety_concern || report.highest_severity === "紧急"
      ? "error"
      : report.has_fault
        ? "pending"
        : "good");

  const summaryBox = $("#video-summary-box");
  summaryBox.replaceChildren();
  summaryBox.append(
    el(
      "p",
      report.safety_concern ? "ai-warning fault-urgent-banner" : "ai-meta-box",
      `${report.overall_summary}（视频时长 ${report.duration_sec}s · 采样 ${report.sampled_frames} 帧 · ` +
        `最高 PatchCore 异常分 ${Number(report.max_anomaly_score || 0).toFixed(2)} · 耗时 ${report.elapsed_ms} ms）`,
    ),
  );
  if ((report.dynamic_anomalies || []).length) {
    const dyn = el("div", "video-sub-list");
    dyn.append(el("strong", null, "光流与跨帧动态机械异常："));
    const ul = el("ul");
    report.dynamic_anomalies.forEach((item) => ul.append(el("li", null, item)));
    dyn.append(ul);
    summaryBox.append(dyn);
  }
  if ((report.recommended_actions || []).length) {
    const rec = el("div", "video-sub-list");
    rec.append(el("strong", null, "建议优先排查步骤："));
    const ol = el("ol");
    report.recommended_actions.forEach((item) => ol.append(el("li", null, item)));
    rec.append(ol);
    summaryBox.append(rec);
  }
  renderOpticalFlowChart(report.optical_flow);

  const tl = $("#video-timeline");
  tl.replaceChildren();
  (report.timeline || []).forEach((item, idx) => {
    const card = el(
      "button",
      "video-frame-card" +
        (item.has_fault || item.fault_count > 0 ? " has-fault" : "") +
        (idx === state.activeVideoFrame ? " selected" : ""),
    );
    card.type = "button";
    const thumb = el("img");
    thumb.src = item.heatmap_url || item.evidence.image_url;
    thumb.alt = `第 ${item.frame_index} 帧 ${item.timestamp_label}`;
    const meta = el("div", "video-frame-meta");
    const head = el("div", "video-frame-head");
    head.append(
      el("strong", null, `#${item.frame_index} · ${item.timestamp_label}`),
      el(
        "span",
        "status " +
          (item.evidence.safety_concern
            ? "error"
            : item.fault_count > 0 || (item.anomaly_score || 0) >= 0.5
              ? "pending"
              : "good"),
        item.fault_count > 0
          ? `${item.fault_count} 处 · 分 ${Number(item.anomaly_score || 0).toFixed(2)}`
          : `异常分 ${Number(item.anomaly_score || 0).toFixed(2)}`,
      ),
    );
    const labels = (item.detections || [])
      .map((d) => d.label_zh || d.label)
      .slice(0, 2)
      .join(" / ");
    meta.append(
      head,
      el("p", "small-note", labels || item.frame_summary || "未见明显可见故障"),
    );
    card.append(thumb, meta);
    card.addEventListener("click", async () => {
      state.activeVideoFrame = idx;
      const vid = $("#uploaded-video");
      if (vid && Number.isFinite(item.timestamp_sec) && vid.readyState >= 1) {
        vid.currentTime = item.timestamp_sec;
      }
      await showResult(item.evidence, { skipRefresh: true });
      renderVideoReport();
      $("#drop-zone").scrollIntoView({ behavior: "smooth", block: "nearest" });
    });
    tl.append(card);
  });
}
async function runVideoAnalysis() {
  if (state.busy || !state.videoFile) return;
  const engine = selectedVisionEngine();
  if (!engineReady(engine)) {
    return toast("所选视觉识别引擎尚未就绪，请检查配置或切换引擎", true);
  }
  const sampleFrames = Number($("#video-sample-frames")?.value || 6);
  try {
    setBusy(
      true,
      `正在运行稠密光流振动分析 + PatchCore 热力图分析（${sampleFrames} 帧）`,
      "自动计算光流运动频谱、抽取关键帧生成异常热力图并融合语义诊断",
    );
    const form = new FormData();
    form.append("file", state.videoFile);
    form.append("engine", engine);
    form.append("device_id", state.deviceId || "RB-014");
    const report = await api(
      `/api/vision/video/analyze?sample_frames=${encodeURIComponent(sampleFrames)}&confidence=${encodeURIComponent($("#threshold").value)}`,
      { method: "POST", body: form },
    );
    state.videoReport = report;
    $("#video-meta").textContent =
      `${report.duration_sec}s · ${report.sampled_frames} 帧 · 光流：${report.optical_flow?.vibration_level || "-"}`;
    $("#video-meta").className =
      "status " + (report.safety_concern ? "error" : report.has_fault ? "pending" : "good");
    const firstFaultIdx = (report.timeline || []).findIndex(
      (x) => x.fault_count > 0 || x.has_fault,
    );
    state.activeVideoFrame = firstFaultIdx >= 0 ? firstFaultIdx : 0;
    renderVideoReport();
    if (report.timeline && report.timeline[state.activeVideoFrame]) {
      await showResult(report.timeline[state.activeVideoFrame].evidence);
    } else {
      await refresh();
    }
    toast(
      `视频工业视觉分析完成：最高异常分 ${Number(report.max_anomaly_score || 0).toFixed(2)}，光流状态「${report.optical_flow?.vibration_level || "-"}」`,
    );
  } catch (e) {
    toast(e.message, true);
  } finally {
    setBusy(false);
  }
}
$("#run-video-analyze")?.addEventListener("click", runVideoAnalysis);
$("#load-demo").addEventListener("click", async () => {
  if (state.busy) return;
  try {
    closeCamera();
    closeVideoMode(false);
    setBusy(true, "正在载入演示标注", "固定标注，不运行模型");
    await showResult(await jsonPost("/api/vision/demo", {}));
    state.file = null;
    state.capture = null;
    updateCameraControls();
    toast("已载入固定演示框；这不是模型检测结果");
  } catch (e) {
    toast(e.message, true);
  } finally {
    setBusy(false);
  }
});
async function runDetection() {
  if (state.busy || state.cameraOpen) return;
  if (state.videoFile) {
    return runVideoAnalysis();
  }
  const engine = selectedVisionEngine();
  try {
    setBusy(
      true,
      engine === "industrial_fusion"
        ? "正在执行 PatchCore 热力图 + ORB/SSIM + VLM 融合检测"
        : "正在执行本地 PatchCore + ORB/SSIM 异常热力图检测",
      "正在提取深度特征、计算结构残差与异常热点分布，请稍候",
    );
    let file = state.file;
    if (!file) {
      const response = await fetch("/api/demo/image");
      if (!response.ok) throw new Error("无法读取合成示意图");
      file = new File([await response.blob()], "robot-demo.png", {
        type: "image/png",
      });
    }
    const form = new FormData();
    form.append("file", file);
    form.append("synthetic", String(!state.file));
    form.append("engine", engine);
    form.append("device_id", state.deviceId || "RB-014");
    if (state.file && state.capture?.source === "camera") {
      form.append("capture_source", "camera");
      form.append("captured_at", state.capture.captured_at);
      form.append("camera_label", state.capture.device_label);
    }
    const detectionResult = await api(
      "/api/vision/detect?confidence=" +
        encodeURIComponent($("#threshold").value),
      { method: "POST", body: form },
    );
    await showResult(detectionResult);
    const count = detectionResult.detections.length;
    const scoreTxt =
      detectionResult.anomaly_score !== undefined
        ? `（异常分 ${Number(detectionResult.anomaly_score).toFixed(2)}）`
        : "";
    toast(
      count > 0
        ? `工业异常检测完成${scoreTxt}：定位 ${count} 处疑似异常/故障区域`
        : `工业异常检测完成${scoreTxt}：未发现显著偏离正常态的异常热点`,
    );
  } catch (e) {
    toast(e.message, true);
  } finally {
    setBusy(false);
  }
}
$("#run-detection").addEventListener("click", runDetection);
$("#attach-evidence").addEventListener("click", async () => {
  if (!state.result) return toast("请先运行检测或载入演示标注", true);
  if (!$("#review-confirm").checked)
    return toast("请先核对原图并勾选人工确认", true);
  const button = $("#attach-evidence");
  button.disabled = true;
  try {
    await jsonPost(
      "/api/orders/" +
        encodeURIComponent(state.orderId) +
        "/evidence/" +
        state.result.id,
      {
        confirmed: true,
        note: $("#review-note").value,
      },
    );
    await refresh();
    $("#evidence-status").textContent =
      "已关联 " + state.orderId + "，刷新后仍可在交接页查看。";
    toast("视觉证据已保存到当前工单");
  } catch (e) {
    toast(e.message, true);
  } finally {
    button.disabled = false;
  }
});
$("#save-observation").addEventListener("click", async () => {
  const checked = $('input[name="observation"]:checked');
  const note = $("#observation-note").value.trim();
  if (!checked && !note) return toast("请选择已有记录或填写现场观察", true);
  const text = [checked ? checked.value : "", note].filter(Boolean).join("；");
  const button = $("#save-observation");
  button.disabled = true;
  try {
    await jsonPost(
      "/api/orders/" + encodeURIComponent(state.orderId) + "/observations",
      {
        id: crypto.randomUUID(),
        text,
      },
    );
    await refresh();
    $("#observation-note").value = "";
    $$('input[name="observation"]').forEach((x) => (x.checked = false));
    toast("现场记录已保存");
  } catch (e) {
    toast(e.message, true);
  } finally {
    button.disabled = false;
  }
});
$("#save-handoff").addEventListener("click", async () => {
  const button = $("#save-handoff");
  button.disabled = true;
  try {
    const result = await jsonPost(
      "/api/orders/" + encodeURIComponent(state.orderId) + "/handoff",
      {
        assignee: $("#assignee").value,
        note: $("#handoff-note").value,
        allow_multiple: true,
        request_id: crypto.randomUUID(),
        shift: $("#handoff-shift").value,
        completed_work: $("#handoff-completed").value,
        pending_items: $("#handoff-pending").value,
      },
    );
    $("#handoff-completed").value = "";
    $("#handoff-pending").value = "";
    $("#handoff-note").value = "";
    await refresh();
    toast(
      result.already_handed_off
        ? "该交接已存在，未重复创建"
        : "跨班次交接记录已保存",
    );
  } catch (e) {
    toast(e.message, true);
  } finally {
    button.disabled = false;
  }
});
$("#export-order").addEventListener("click", () => {
  if (!state.data) return;
  const oid = state.orderId;
  const data = {
    exported_at: new Date().toISOString(),
    order_id: oid,
    order: activeOrder(),
    device: activeDevice(),
    observations: state.data.observations.filter((x) => x.order_id === oid),
    evidence: state.data.evidence.filter((x) => x.order_id === oid),
    safety_checks: (state.data.safety_checks || []).filter((x) => x.order_id === oid),
    diagnostic_checks: (state.data.diagnostic_checks || []).filter((x) => x.order_id === oid),
    handoff_logs: (state.data.handoff_logs || []).filter((x) => x.order_id === oid),
  };
  const blob = new Blob([JSON.stringify(data, null, 2)], {
    type: "application/json",
  });
  const url = URL.createObjectURL(blob);
  const a = el("a");
  a.href = url;
  a.download = oid + "-工单交接包.json";
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
  toast("已导出当前工单交接包");
});
async function loadKnowledge() {
  try {
    const status = $("#case-filter-status")?.value || "";
    const qs = status ? "?case_status=" + encodeURIComponent(status) : "";
    const data = await api("/api/knowledge" + qs);
    const s = data.summary || {};
    if ($("#kb-base-count")) {
      $("#kb-base-count").textContent = String(s.base_docs ?? 0);
      $("#kb-uploaded-count").textContent = String(s.uploaded_docs ?? 0);
      $("#kb-draft-count").textContent = String(s.draft_cases ?? 0);
      $("#kb-published-count").textContent = String(s.published_cases ?? 0);
    }

    const casesBox = $("#cases-list");
    if (casesBox) {
      casesBox.replaceChildren();
      const cases = data.cases || [];
      if (!cases.length) {
        casesBox.append(
          el(
            "p",
            "empty-copy",
            "暂无经验案例。可在已关闭工单中点击“沉淀为经验案例草稿”或上方起草。",
          ),
        );
      }
      const statusLabels = {
        draft: ["待审核草稿", "pending"],
        published: ["已发布生效", "good"],
        withdrawn: ["已撤回", "neutral"],
      };
      cases.forEach((c) => {
        const [label, tone] = statusLabels[c.status] || [c.status, "neutral"];
        const card = el("div", "checklist-card");
        const top = el("div", "checklist-card-top");
        top.append(
          el("strong", null, `${c.id} · ${c.title} (v${c.version})`),
          el("span", "status " + tone, label),
        );
        card.append(
          top,
          el(
            "p",
            "small-note",
            `适用机型：${c.robot_model}${c.controller ? " / " + c.controller : ""}${c.alarm_code ? " · 报警码 " + c.alarm_code : ""}${c.order_id ? " · 来源 " + c.order_id : ""}`,
          ),
          el("p", "small-note", `现象：${c.symptom}`),
          el("p", "small-note", `根因：${c.actual_cause}`),
          el("p", "small-note", `措施：${c.resolution}`),
        );
        if (c.reviewer) {
          card.append(
            el(
              "p",
              "small-note",
              `审核人：${c.reviewer}${c.review_note ? " · 意见：" + c.review_note : ""}`,
            ),
          );
        }
        const bar = el("div", "pm-exec-bar");
        const noteIn = el("input");
        noteIn.placeholder =
          c.status === "published" ? "填写撤回理由（可选）" : "填写工程师审核意见（可选）";
        if (c.status !== "published") {
          const pubBtn = el(
            "button",
            "button button-primary compact-btn",
            "✓ 审核通过并发布",
          );
          pubBtn.type = "button";
          pubBtn.addEventListener("click", async () => {
            pubBtn.disabled = true;
            try {
              await jsonPost(
                `/api/knowledge/cases/${encodeURIComponent(c.id)}/publish`,
                {
                  reviewer: "审核工程师",
                  review_note: noteIn.value.trim(),
                },
              );
              await loadKnowledge();
              toast(`经验案例 ${c.id} 已审核发布，实时生效参与检索`);
            } catch (err) {
              toast(err.message, true);
            } finally {
              pubBtn.disabled = false;
            }
          });
          bar.append(noteIn, pubBtn);
        } else {
          const wdBtn = el("button", "button button-light compact-btn", "撤回下线");
          wdBtn.type = "button";
          wdBtn.addEventListener("click", async () => {
            wdBtn.disabled = true;
            try {
              await jsonPost(
                `/api/knowledge/cases/${encodeURIComponent(c.id)}/withdraw`,
                {
                  reviewer: "审核工程师",
                  review_note: noteIn.value.trim() || "内容需修订，暂撤回",
                },
              );
              await loadKnowledge();
              toast(`经验案例 ${c.id} 已撤回，不再参与正式检索`);
            } catch (err) {
              toast(err.message, true);
            } finally {
              wdBtn.disabled = false;
            }
          });
          bar.append(noteIn, wdBtn);
        }
        card.append(bar);
        casesBox.append(card);
      });
    }

    const list = $("#knowledge-list");
    list.replaceChildren();
    (data.items || []).forEach((item) => {
      const detail = el("details", "knowledge-item");
      const summary = el("summary");
      const countLabel =
        item.count === null || item.count === undefined
          ? item.synthetic
            ? "示例文档"
            : "企业文档"
          : `${item.count} ${item.unit || "条"}`;
      summary.append(
        el("span", null, item.name),
        el(
          "span",
          "status " + (item.synthetic ? "neutral" : "good"),
          (item.synthetic ? "样例 · " : "企业 · ") + countLabel,
        ),
      );
      detail.append(summary, el("pre", null, item.excerpt));
      list.append(detail);
    });
  } catch (e) {
    toast(e.message, true);
  }
}
$("#run-ai").addEventListener("click", async () => {
  const description = $("#fault-description").value.trim();
  if (description.length < 3) return toast("请补充具体故障现象", true);
  const button = $("#run-ai");
  button.disabled = true;
  button.textContent = "正在调用诊断服务…";
  try {
    const dev = activeDevice();
    const result = await jsonPost("/api/diagnosis", {
      description,
      order_id: state.orderId,
      robot_model: dev?.model || undefined,
    });
    const container = $("#ai-result");
    container.hidden = false;
    container.replaceChildren();
    container.className = "ai-answer";
    const d = result.diagnosis || {};
    const header = el("div", "ai-answer-head");
    header.append(
      el("h3", null, `AI 诊断建议 · ${d.fault_type || "待定类别"}`),
      el(
        "span",
        "status " + (d.need_human ? "pending" : "good"),
        `参考置信度 ${Math.round((d.confidence || 0) * 100)}%${d.need_human ? " · 建议转人工复核" : ""}`,
      ),
    );
    container.append(header);
    if (d.need_human) {
      container.append(
        el(
          "p",
          "ai-warning",
          "⚠ 触发人工接管门禁：当前证据不足或风险较高，请由工程师结合现场检查复核后再动作。",
        ),
      );
    }
    container.append(el("strong", "ai-subhead", "候选原因排序"));
    const causes = d.possible_causes || [];
    if (causes.length) {
      const list = el("ol");
      causes.forEach((x) => list.append(el("li", null, x)));
      container.append(list);
    } else {
      container.append(el("p", "small-note", "暂无充分依据锁定原因，请先补齐现场信息。"));
    }
    const steps = d.repair_steps || [];
    if (steps.length) {
      container.append(el("strong", "ai-subhead", "建议排查 / 维修步骤"));
      const stepList = el("ol");
      steps.forEach((x) => stepList.append(el("li", null, x)));
      container.append(stepList);
    }
    if (d.spare_parts) {
      container.append(
        el("p", "ai-meta-box", "历史同类工单参考备件：" + d.spare_parts),
      );
    }
    if (d.notes) {
      container.append(el("p", "small-note", "补充说明：" + d.notes));
    }
    container.append(el("p", "small-note", result.notice));
    const ev = el("details");
    ev.append(
      el(
        "summary",
        null,
        `查看检索引用（${(d.evidence || []).length} 条）`,
      ),
    );
    (d.evidence || []).forEach((x) =>
      ev.append(
        el(
          "p",
          null,
          `${x.source_doc}${x.page ? " / " + x.page : ""}：${x.quote}`,
        ),
      ),
    );
    container.append(ev);
    toast("诊断建议已返回，请核对引用与设备适用性");
  } catch (e) {
    toast(e.message, true);
  } finally {
    button.disabled = false;
    button.textContent = "调用现有 AI 诊断 ↗";
  }
});

// Phase 1 factory operation handlers
$("#active-order-select").addEventListener("change", (e) => {
  switchOrder(e.target.value);
});
$("#order-filter-status").addEventListener("change", () => renderData());
$("#toggle-new-order").addEventListener("click", () => {
  $("#new-order-form").hidden = !$("#new-order-form").hidden;
});
$("#cancel-new-order").addEventListener("click", () => {
  $("#new-order-form").hidden = true;
});
$("#new-order-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const btn = $("#create-order-btn");
  btn.disabled = true;
  try {
    const created = await jsonPost("/api/orders", {
      device: $("#new-order-device").value,
      priority: $("#new-order-priority").value,
      alarm_code: $("#new-order-alarm").value.trim(),
      fault_category: $("#new-order-category").value,
      reporter: $("#new-order-reporter").value.trim() || "产线报修",
      assignee: $("#new-order-assignee").value.trim() || "待分派",
      description: $("#new-order-desc").value.trim(),
    });
    $("#new-order-form").reset();
    $("#new-order-form").hidden = true;
    state.orderId = created.id;
    state.deviceId = created.device;
    state.lastSyncedOrderId = null;
    await refresh();
    agentWorkbench.resetForOrder();
    toast(`报修工单 ${created.id} 已创建并设为当前工单`);
  } catch (err) {
    toast(err.message, true);
  } finally {
    btn.disabled = false;
  }
});

$("#toggle-new-device").addEventListener("click", () => {
  $("#new-device-form").hidden = !$("#new-device-form").hidden;
});
$("#cancel-new-device").addEventListener("click", () => {
  $("#new-device-form").hidden = true;
});
$("#new-device-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const btn = $("#create-device-btn");
  btn.disabled = true;
  try {
    const dev = await jsonPost("/api/devices", {
      id: $("#dev-id").value.trim(),
      name: $("#dev-name").value.trim(),
      brand: $("#dev-brand").value.trim() || "通用示范",
      model: $("#dev-model").value.trim() || "generic-six-axis",
      line: $("#dev-line").value.trim(),
      controller: $("#dev-controller").value.trim(),
      firmware: $("#dev-firmware").value.trim(),
      status: $("#dev-status").value,
      runtime_hours: Number($("#dev-hours").value || 0),
    });
    $("#new-device-form").reset();
    $("#new-device-form").hidden = true;
    state.deviceId = dev.id;
    await refresh();
    toast(`设备 ${dev.id} 已加入资产台账`);
  } catch (err) {
    toast(err.message, true);
  } finally {
    btn.disabled = false;
  }
});
$("#update-device-status").addEventListener("click", async () => {
  const dev = activeDevice();
  if (!dev) return;
  try {
    await jsonPatch("/api/devices/" + encodeURIComponent(dev.id), {
      status: $("#device-status-select").value,
    });
    await refresh();
    toast(`设备 ${dev.id} 状态已更新`);
  } catch (err) {
    toast(err.message, true);
  }
});
$("#copy-device-link").addEventListener("click", async () => {
  const dev = activeDevice();
  if (!dev) return;
  const link = `${location.origin}/?device=${encodeURIComponent(dev.id)}#devices`;
  try {
    await navigator.clipboard.writeText(link);
    toast("已复制设备扫码直达链接：" + link);
  } catch {
    toast("设备直达链接：" + link);
  }
});
$("#report-for-device").addEventListener("click", () => {
  const dev = activeDevice();
  selectView("overview");
  $("#new-order-form").hidden = false;
  if (dev) $("#new-order-device").value = dev.id;
  $("#new-order-desc").focus();
});

$("#save-safety-check").addEventListener("click", async () => {
  const btn = $("#save-safety-check");
  btn.disabled = true;
  try {
    await jsonPost(
      "/api/orders/" + encodeURIComponent(state.orderId) + "/safety-checks",
      {
        work_type: $("#loto-work-type").value,
        estop_verified: $("#loto-estop").checked,
        power_locked: $("#loto-power").checked,
        zero_energy_verified: $("#loto-zero").checked,
        fence_cleared: $("#loto-fence").checked,
        ppe_checked: $("#loto-ppe").checked,
        lock_tag_no: $("#loto-lock-no").value.trim(),
        live_work_permit: $("#loto-permit-no").value.trim(),
        operator_name: $("#loto-operator").value.trim() || "现场维修员",
        note: $("#loto-note").value.trim(),
      },
    );
    $("#loto-note").value = "";
    await refresh();
    toast("作业前 LOTO / 安全确认已签认落盘");
  } catch (err) {
    toast(err.message, true);
  } finally {
    btn.disabled = false;
  }
});

$("#save-check-btn").addEventListener("click", async () => {
  const title = $("#check-step-title").value.trim();
  if (!title) return toast("请填写或选择待回填的检查项", true);
  const btn = $("#save-check-btn");
  btn.disabled = true;
  try {
    await jsonPost(
      "/api/orders/" + encodeURIComponent(state.orderId) + "/checks",
      {
        step_title: title,
        hypothesis: $("#check-hypothesis").value.trim(),
        measured_value: $("#check-measured-value").value.trim(),
        unit: $("#check-unit").value.trim(),
        conclusion: $("#check-conclusion").value,
        note: $("#check-note").value.trim(),
        operator_name: $("#check-operator").value.trim(),
      },
    );
    $("#check-measured-value").value = "";
    $("#check-note").value = "";
    await refresh();
    await loadChecklist();
    toast("检查结果已记录，候选假设状态已更新");
  } catch (err) {
    toast(err.message, true);
  } finally {
    btn.disabled = false;
  }
});

$("#accept-order-btn").addEventListener("click", async () => {
  const order = activeOrder();
  if (!order) return;
  const btn = $("#accept-order-btn");
  btn.disabled = true;
  try {
    await jsonPost(
      "/api/orders/" + encodeURIComponent(order.id) + "/accept",
      {
        assignee:
          order.assignee && order.assignee !== "待分派"
            ? order.assignee
            : "现场维修员",
        note: "工单闭环页确认接单并开始排查",
      },
    );
    await refresh();
    toast(`已接单 ${order.id}，工单进入处理中`);
  } catch (err) {
    toast(err.message, true);
  } finally {
    btn.disabled = false;
  }
});

$("#close-order-btn").addEventListener("click", async () => {
  const btn = $("#close-order-btn");
  btn.disabled = true;
  try {
    const res = await jsonPost(
      "/api/orders/" + encodeURIComponent(state.orderId) + "/close",
      {
        actual_cause: $("#close-actual-cause").value.trim(),
        repair_actions: $("#close-repair-actions").value.trim(),
        verification_result: $("#close-verification-result").value,
        verification_note: $("#close-verification-note").value.trim(),
        loto_removed: $("#close-loto-removed").checked,
        verified_by: $("#close-verified-by").value.trim() || "设备工程师",
        require_safety_check: true,
      },
    );
    await refresh();
    toast(
      res.status === "已关闭"
        ? `工单 ${res.order_id} 已试机验收关闭（停机 ${res.downtime_minutes ?? 0} 分钟）`
        : "试机未通过，工单已退回处理中继续排查",
    );
  } catch (err) {
    toast(err.message, true);
  } finally {
    btn.disabled = false;
  }
});

$("#reopen-order-btn").addEventListener("click", async () => {
  const reason = $("#reopen-reason").value.trim();
  if (reason.length < 3) return toast("请填写复发原因说明", true);
  const btn = $("#reopen-order-btn");
  btn.disabled = true;
  try {
    const created = await jsonPost(
      "/api/orders/" + encodeURIComponent(state.orderId) + "/reopen",
      {
        reason,
        priority: $("#reopen-priority").value,
      },
    );
    $("#reopen-reason").value = "";
    state.orderId = created.id;
    state.deviceId = created.device;
    state.lastSyncedOrderId = null;
    await refresh();
    agentWorkbench.resetForOrder();
    toast(`已生成复发重开工单 ${created.id}`);
  } catch (err) {
    toast(err.message, true);
  } finally {
    btn.disabled = false;
  }
});

// Industrial vision: manual bbox annotation, structured alarm/appearance extraction & dataset export
const imageWrap = $("#image-wrap");
const drawPreview = $("#draw-preview-box");
function updateDraftBoxPreview(bbox) {
  if (!drawPreview) return;
  if (!bbox) {
    drawPreview.hidden = true;
    return;
  }
  const [x1, y1, x2, y2] = bbox;
  drawPreview.hidden = false;
  drawPreview.style.left = x1 * 100 + "%";
  drawPreview.style.top = y1 * 100 + "%";
  drawPreview.style.width = (x2 - x1) * 100 + "%";
  drawPreview.style.height = (y2 - y1) * 100 + "%";
}
function normPointer(e) {
  const rect = imageWrap.getBoundingClientRect();
  return [
    Math.min(1, Math.max(0, (e.clientX - rect.left) / rect.width)),
    Math.min(1, Math.max(0, (e.clientY - rect.top) / rect.height)),
  ];
}
$("#toggle-draw-mode").addEventListener("change", (e) => {
  state.drawMode = e.target.checked;
  imageWrap.classList.toggle("draw-active", state.drawMode);
  if (state.drawMode && !state.result?.id) {
    toast("请先点击“运行工业融合异常检测”或“体验演示标注”保存当前照片，再进行拖拽标框", true);
  }
  renderAnnotations();
});
imageWrap.addEventListener("pointerdown", (e) => {
  if (!state.drawMode || !state.result?.id) return;
  e.preventDefault();
  imageWrap.setPointerCapture?.(e.pointerId);
  const [x, y] = normPointer(e);
  state.drawing = { x, y };
  updateDraftBoxPreview([x, y, x, y]);
});
imageWrap.addEventListener("pointermove", (e) => {
  if (!state.drawing) return;
  const [cx, cy] = normPointer(e);
  const bbox = [
    Math.min(state.drawing.x, cx),
    Math.min(state.drawing.y, cy),
    Math.max(state.drawing.x, cx),
    Math.max(state.drawing.y, cy),
  ];
  updateDraftBoxPreview(bbox);
});
imageWrap.addEventListener("pointerup", (e) => {
  if (!state.drawing) return;
  const [cx, cy] = normPointer(e);
  const x1 = Math.min(state.drawing.x, cx);
  const y1 = Math.min(state.drawing.y, cy);
  const x2 = Math.max(state.drawing.x, cx);
  const y2 = Math.max(state.drawing.y, cy);
  state.drawing = null;
  if (x2 - x1 < 0.015 || y2 - y1 < 0.015) {
    state.draftBbox = null;
    updateDraftBoxPreview(null);
    toast("框选区域过小，请按住拖拽框选缺陷区域", true);
  } else {
    state.draftBbox = [x1, y1, x2, y2];
    updateDraftBoxPreview(state.draftBbox);
  }
  renderAnnotations();
});
$("#clear-draw-bbox").addEventListener("click", () => {
  state.draftBbox = null;
  updateDraftBoxPreview(null);
  renderAnnotations();
});
$("#save-annotation").addEventListener("click", async () => {
  if (!state.result?.id) return toast("请先保存或检测一张照片", true);
  if (!state.draftBbox) return toast("请先在原图上拖拽框选缺陷区域", true);
  const btn = $("#save-annotation");
  btn.disabled = true;
  try {
    const res = await jsonPost(
      `/api/vision/evidence/${encodeURIComponent(state.result.id)}/annotations`,
      {
        order_id: state.orderId,
        label: $("#ann-label").value,
        severity: $("#ann-severity").value,
        bbox: state.draftBbox,
        note: $("#ann-note").value.trim(),
      },
    );
    state.annotations = res.annotations || [];
    state.draftBbox = null;
    $("#ann-note").value = "";
    updateDraftBoxPreview(null);
    renderResult();
    loadDatasetSummary();
    await refresh();
    toast("工业缺陷标框已保存并同步至当前证据");
  } catch (err) {
    toast(err.message, true);
  } finally {
    btn.disabled = !state.result?.id || !state.draftBbox;
  }
});
$("#export-yolo-dataset").addEventListener("click", async () => {
  const btn = $("#export-yolo-dataset");
  btn.disabled = true;
  try {
    const res = await jsonPost("/api/vision/dataset/export", {});
    const out = $("#dataset-export-output");
    out.hidden = false;
    out.textContent =
      `已导出真实工业训练集：${res.image_count} 张图 / ${res.total_boxes} 个标注框\n` +
      `配置文件：${res.dataset_yaml}\n` +
      `微调命令：${res.train_command}`;
    toast(`已导出 ${res.image_count} 张工业缺陷训练样本`);
  } catch (err) {
    toast(err.message, true);
  } finally {
    btn.disabled = false;
  }
});
$("#run-vision-analyze").addEventListener("click", async () => {
  if (!state.result?.id) {
    return toast("请先运行检测或载入示例影像，使图片入库后再执行结构化提取", true);
  }
  const btn = $("#run-vision-analyze");
  btn.disabled = true;
  btn.textContent = "正在提取结构化信息…";
  try {
    const task = $("#vision-analyze-task").value;
    const res = await jsonPost(
      `/api/vision/evidence/${encodeURIComponent(state.result.id)}/analyze`,
      {
        task,
        allow_model: $("#vision-allow-model").checked,
      },
    );
    const box = $("#vision-analyze-result");
    box.replaceChildren();
    const card = el("div", "mini-timeline-item");
    card.append(
      el("strong", null, `模式：${res.mode} · ${formatTime(res.analyzed_at)}`),
      el("p", "small-note", res.notice),
    );
    if (task === "alarm_screen") {
      const d = res.data || {};
      if (d.alarm_code) $("#apply-alarm-code").value = d.alarm_code;
      if (d.axis) $("#apply-alarm-axis").value = d.axis;
      if (d.alarm_text) $("#apply-alarm-text").value = d.alarm_text;
      if ((d.ambiguous_chars || []).length) {
        card.append(
          el("p", "small-note", "易混淆提醒：" + d.ambiguous_chars.join("；")),
        );
      }
    } else if (task === "appearance") {
      const findings = res.data?.findings || [];
      if (findings.length) {
        findings.forEach((f) =>
          card.append(
            el(
              "p",
              "small-note",
              `[${f.severity}] ${f.category}${f.location ? "（" + f.location + "）" : ""}：${f.description}${f.safety_concern ? " ⚠ 安全隐患" : ""}`,
            ),
          ),
        );
      } else if (res.data?.overall_note) {
        card.append(el("p", "small-note", res.data.overall_note));
      }
    } else if (task === "nameplate") {
      const d = res.data || {};
      const pairs = [
        ["资产号", d.device_id],
        ["品牌", d.brand],
        ["机型", d.model],
        ["控制器", d.controller],
        ["序列号", d.serial_no],
      ].filter(([, v]) => v);
      card.append(
        el(
          "p",
          "small-note",
          pairs.length
            ? pairs.map(([k, v]) => `${k}：${v}`).join(" · ")
            : "未自动识别到铭牌文字，请人工对照设备档案核对。",
        ),
      );
    }
    box.append(card);
    toast("结构化提取已完成，请人工核对结果");
  } catch (err) {
    toast(err.message, true);
  } finally {
    btn.disabled = false;
    btn.textContent = "提取当前照片结构化信息 ↗";
  }
});
$("#apply-alarm-btn").addEventListener("click", async () => {
  if (!state.result?.id) {
    return toast("请先保存或检测一张示教器照片作为视觉证据", true);
  }
  const alarmText = $("#apply-alarm-text").value.trim();
  if (alarmText.length < 2) {
    return toast("请填写核对后的示教器报警原文", true);
  }
  const btn = $("#apply-alarm-btn");
  btn.disabled = true;
  try {
    const res = await jsonPost(
      `/api/vision/evidence/${encodeURIComponent(state.result.id)}/apply-alarm`,
      {
        order_id: state.orderId,
        alarm_code: $("#apply-alarm-code").value.trim(),
        axis: $("#apply-alarm-axis").value.trim(),
        alarm_text: alarmText,
      },
    );
    await refresh();
    toast(
      `已将示教器报警${res.alarm_code ? " " + res.alarm_code : ""}写入工单 ${res.order_id}`,
    );
  } catch (err) {
    toast(err.message, true);
  } finally {
    btn.disabled = false;
  }
});

// Phase 3: Spare parts inventory, order part consumption & TPM preventive maintenance
async function loadOrderParts() {
  const select = $("#order-part-sku");
  const list = $("#order-parts-list");
  if (!select || !list) return;
  try {
    const [partsRes, usagesRes] = await Promise.all([
      api("/api/parts"),
      api(`/api/orders/${encodeURIComponent(state.orderId)}/parts`),
    ]);
    const prev = select.value;
    select.replaceChildren();
    (partsRes.parts || []).forEach((p) => {
      const opt = el(
        "option",
        null,
        `${p.sku} · ${p.name}（余 ${p.stock_qty} ${p.unit}）`,
      );
      opt.value = p.sku;
      select.append(opt);
    });
    if (prev && (partsRes.parts || []).some((p) => p.sku === prev)) {
      select.value = prev;
    }
    $("#order-parts-cost").textContent = `合计 ¥${usagesRes.total_cost || 0}`;
    list.replaceChildren();
    const usages = usagesRes.usages || [];
    if (!usages.length) {
      list.append(el("p", "small-note", "本工单尚无备件领用消耗记录。"));
      return;
    }
    usages.forEach((u) => {
      const row = el("div", "mini-timeline-item");
      row.append(
        el("strong", null, `${u.sku} · ${u.part_name} × ${u.qty} ${u.unit}`),
        el(
          "p",
          "small-note",
          `${formatTime(u.created_at)} · 领用人：${u.operator_name}${u.note ? " · " + u.note : ""}`,
        ),
      );
      list.append(row);
    });
  } catch (err) {
    toast(err.message, true);
  }
}

async function loadOperations() {
  const plansBox = $("#pm-plans-list");
  const execsBox = $("#pm-executions-list");
  const partsBox = $("#parts-list");
  if (!plansBox || !partsBox) return;
  try {
    const lowOnly = $("#parts-low-only")?.checked ? "true" : "false";
    const [plansRes, execsRes, partsRes] = await Promise.all([
      api("/api/pm/plans"),
      api("/api/pm/executions?limit=15"),
      api("/api/parts?low_stock_only=" + lowOnly),
    ]);

    plansBox.replaceChildren();
    const plans = plansRes.plans || [];
    if (!plans.length) {
      plansBox.append(el("p", "empty-copy", "暂无点检保养计划。"));
    }
    plans.forEach((plan) => {
      const card = el(
        "div",
        "checklist-card " + (plan.is_overdue ? "status-confirmed" : ""),
      );
      const top = el("div", "checklist-card-top");
      top.append(
        el("strong", null, `${plan.device_id} · ${plan.title}`),
        el(
          "span",
          "status " + (plan.is_overdue ? "error" : "good"),
          plan.is_overdue
            ? "⚠ 已逾期"
            : `距下次 ${plan.days_remaining ?? "-"} 天`,
        ),
      );
      card.append(
        top,
        el(
          "p",
          "small-note",
          `周期：每 ${plan.cycle_days} 天 · 下次到期：${formatTime(plan.next_due_at)}` +
            (plan.last_done_at ? ` · 上次完成：${formatTime(plan.last_done_at)}` : ""),
        ),
      );
      if ((plan.checklist_items || []).length) {
        card.append(
          el("p", "small-note", "要点：" + plan.checklist_items.join("；")),
        );
      }
      const execBox = el("div", "pm-exec-bar");
      const resultSel = el("select");
      resultSel.append(
        new Option("点检正常", "normal"),
        new Option("发现异常（转工单）", "abnormal"),
      );
      const findingsIn = el("input");
      findingsIn.placeholder = "点检记录/异常描述（异常必填）";
      const runBtn = el("button", "button button-light compact-btn", "提交点检");
      runBtn.type = "button";
      runBtn.addEventListener("click", async () => {
        runBtn.disabled = true;
        try {
          const out = await jsonPost(
            `/api/pm/plans/${encodeURIComponent(plan.id)}/execute`,
            {
              inspector: "现场巡检员",
              result: resultSel.value,
              findings: findingsIn.value.trim(),
              create_order: resultSel.value === "abnormal",
              priority: "P1-一般",
            },
          );
          await refresh();
          await loadOperations();
          if (out.generated_order_id) {
            toast(`点检异常已自动生成工单 ${out.generated_order_id}`);
          } else {
            toast(`已完成「${plan.title}」点检，下次周期已自动推进`);
          }
        } catch (err) {
          toast(err.message, true);
        } finally {
          runBtn.disabled = false;
        }
      });
      execBox.append(resultSel, findingsIn, runBtn);
      card.append(execBox);
      plansBox.append(card);
    });

    execsBox.replaceChildren();
    const execs = execsRes.executions || [];
    if (!execs.length) {
      execsBox.append(el("p", "small-note", "尚无点检保养执行记录。"));
    }
    execs.forEach((ex) => {
      const row = el("div", "mini-timeline-item");
      row.append(
        el(
          "strong",
          null,
          `[${ex.result === "normal" ? "正常" : "异常"}] ${ex.device_id} · ${ex.plan_title}`,
        ),
        el(
          "p",
          "small-note",
          `${formatTime(ex.created_at)} · 点检人：${ex.inspector}` +
            (ex.findings ? ` · ${ex.findings}` : ""),
        ),
      );
      if (ex.generated_order_id) {
        const goOrder = el(
          "button",
          "text-button",
          `查看转出工单 ${ex.generated_order_id} →`,
        );
        goOrder.type = "button";
        goOrder.addEventListener("click", () => {
          switchOrder(ex.generated_order_id);
          selectView("diagnosis");
        });
        row.append(goOrder);
      }
      execsBox.append(row);
    });

    partsBox.replaceChildren();
    const parts = partsRes.parts || [];
    if (!parts.length) {
      partsBox.append(el("p", "empty-copy", "当前条件下暂无备件记录。"));
    }
    parts.forEach((p) => {
      const card = el(
        "div",
        "checklist-card " + (p.is_low_stock ? "status-confirmed" : ""),
      );
      const top = el("div", "checklist-card-top");
      top.append(
        el("strong", null, `${p.sku} · ${p.name}`),
        el(
          "span",
          "status " + (p.is_low_stock ? "error" : "good"),
          p.is_low_stock
            ? `⚠ 低库存 ${p.stock_qty}/${p.min_stock} ${p.unit}`
            : `库存 ${p.stock_qty} ${p.unit}`,
        ),
      );
      card.append(
        top,
        el(
          "p",
          "small-note",
          `分类：${p.category} · 适配：${p.compatible_models} · 货位：${p.location || "-"} · 单价 ¥${p.unit_cost}`,
        ),
      );
      const acts = el("div", "action-row");
      const restockBtn = el("button", "button button-light compact-btn", "＋ 补货 5");
      restockBtn.type = "button";
      restockBtn.addEventListener("click", async () => {
        try {
          await jsonPost(`/api/parts/${encodeURIComponent(p.sku)}/restock`, {
            delta: 5,
            note: "工作台快速入库补货",
          });
          await refresh();
          await loadOperations();
          toast(`${p.name} 已入库补货 5 ${p.unit}`);
        } catch (err) {
          toast(err.message, true);
        }
      });
      const useBtn = el(
        "button",
        "text-button",
        `领用 1 ${p.unit}至当前工单`,
      );
      useBtn.type = "button";
      useBtn.addEventListener("click", async () => {
        try {
          await jsonPost(
            `/api/orders/${encodeURIComponent(state.orderId)}/parts`,
            {
              sku: p.sku,
              qty: 1,
              note: "从备件台账快速领用",
            },
          );
          await refresh();
          await loadOperations();
          toast(`已领用 1 ${p.unit} ${p.name} 至工单 ${state.orderId}`);
        } catch (err) {
          toast(err.message, true);
        }
      });
      acts.append(restockBtn, useBtn);
      card.append(acts);
      partsBox.append(card);
    });
  } catch (err) {
    toast(err.message, true);
  }
}

$("#parts-low-only")?.addEventListener("change", loadOperations);
$("#toggle-new-pm")?.addEventListener("click", () => {
  $("#new-pm-form").hidden = !$("#new-pm-form").hidden;
});
$("#cancel-new-pm")?.addEventListener("click", () => {
  $("#new-pm-form").hidden = true;
});
$("#new-pm-form")?.addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    await jsonPost("/api/pm/plans", {
      device_id: $("#pm-device").value,
      title: $("#pm-title").value.trim(),
      cycle_days: Number($("#pm-cycle").value || 30),
      checklist_items: $("#pm-items")
        .value.split("\n")
        .map((x) => x.trim())
        .filter(Boolean),
    });
    $("#new-pm-form").reset();
    $("#new-pm-form").hidden = true;
    await refresh();
    await loadOperations();
    toast("TPM 保养计划已创建");
  } catch (err) {
    toast(err.message, true);
  }
});

$("#toggle-new-part")?.addEventListener("click", () => {
  $("#new-part-form").hidden = !$("#new-part-form").hidden;
});
$("#cancel-new-part")?.addEventListener("click", () => {
  $("#new-part-form").hidden = true;
});
$("#new-part-form")?.addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    await jsonPost("/api/parts", {
      sku: $("#part-sku").value.trim(),
      name: $("#part-name").value.trim(),
      spec: $("#part-spec").value.trim(),
      category: $("#part-category").value,
      compatible_models: $("#part-models").value.trim() || "generic-six-axis",
      stock_qty: Number($("#part-stock").value || 0),
      min_stock: Number($("#part-min").value || 1),
      unit: $("#part-unit").value.trim() || "件",
      location: $("#part-location").value.trim(),
      unit_cost: Number($("#part-cost").value || 0),
    });
    $("#new-part-form").reset();
    $("#new-part-form").hidden = true;
    await refresh();
    await loadOperations();
    toast("备件物料已入库建档");
  } catch (err) {
    toast(err.message, true);
  }
});

$("#consume-order-part")?.addEventListener("click", async () => {
  const sku = $("#order-part-sku").value;
  if (!sku) return toast("请选择备件", true);
  const btn = $("#consume-order-part");
  btn.disabled = true;
  try {
    const res = await jsonPost(
      `/api/orders/${encodeURIComponent(state.orderId)}/parts`,
      {
        sku,
        qty: Number($("#order-part-qty").value || 1),
        note: $("#order-part-note").value.trim(),
      },
    );
    $("#order-part-note").value = "";
    await refresh();
    await loadOrderParts();
    toast(
      `已领用 ${res.part_name} × ${res.qty}（剩余库存 ${res.remaining_stock}${res.is_low_stock ? " · 已触发低库存预警" : ""}）`,
    );
  } catch (err) {
    toast(err.message, true);
  } finally {
    btn.disabled = false;
  }
});

// Phase 4: Knowledge lifecycle (order -> draft -> publish/withdraw) & controlled doc upload
$("#draft-case-from-order")?.addEventListener("click", async () => {
  const btn = $("#draft-case-from-order");
  btn.disabled = true;
  try {
    const created = await jsonPost("/api/knowledge/cases", {
      order_id: state.orderId,
      author: "现场维修员",
    });
    toast(`已生成经验案例草稿 ${created.id}，前往“知识资料”审核发布`);
    selectView("knowledge");
  } catch (err) {
    toast(err.message, true);
  } finally {
    btn.disabled = false;
  }
});
$("#case-filter-status")?.addEventListener("change", loadKnowledge);
$("#toggle-new-case")?.addEventListener("click", () => {
  $("#new-case-form").hidden = !$("#new-case-form").hidden;
});
$("#cancel-new-case")?.addEventListener("click", () => {
  $("#new-case-form").hidden = true;
});
$("#new-case-form")?.addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    const created = await jsonPost("/api/knowledge/cases", {
      title: $("#case-title").value.trim(),
      robot_model: $("#case-model").value.trim() || "generic-six-axis",
      controller: $("#case-controller").value.trim(),
      alarm_code: $("#case-alarm").value.trim(),
      symptom: $("#case-symptom").value.trim(),
      actual_cause: $("#case-cause").value.trim(),
      resolution: $("#case-resolution").value.trim(),
      spare_parts: $("#case-parts").value.trim(),
    });
    $("#new-case-form").reset();
    $("#new-case-form").hidden = true;
    await loadKnowledge();
    toast(`经验案例草稿 ${created.id} 已保存，待工程师审核发布`);
  } catch (err) {
    toast(err.message, true);
  }
});
$("#kb-upload-btn")?.addEventListener("click", async () => {
  const input = $("#kb-upload-file");
  const file = input?.files?.[0];
  if (!file) return toast("请先选择要上传的 PDF / Markdown / TXT 手册文件", true);
  const btn = $("#kb-upload-btn");
  btn.disabled = true;
  try {
    const form = new FormData();
    form.append("file", file);
    const res = await api("/api/knowledge/upload", { method: "POST", body: form });
    input.value = "";
    $("#kb-upload-status").textContent =
      `已入库：${res.name}${res.pages ? `（共 ${res.pages} 页）` : ""}`;
    await loadKnowledge();
    toast(`企业资料 ${res.name} 已解析并纳入工作台检索`);
  } catch (err) {
    toast(err.message, true);
  } finally {
    btn.disabled = false;
  }
});
const camera = new CameraController($("#camera-video"), {
  onStatus: ({ phase, message }) => {
    const labels = {
      idle: "已关闭",
      requesting: "连接中",
      ready: "实时预览",
      error: "连接失败",
    };
    $("#camera-status").textContent = labels[phase] || phase;
    $("#camera-status").className =
      "status " +
      (phase === "ready" ? "good" : phase === "error" ? "error" : "neutral");
    $("#camera-placeholder").hidden = phase === "ready";
    $("#camera-placeholder strong").textContent =
      phase === "error" ? "暂时无法使用摄像头" : "等待摄像头画面";
    $("#camera-message").textContent = message;
    $("#camera-message").classList.toggle("error-text", phase === "error");
    $("#camera-resolution").textContent =
      phase === "ready"
        ? $("#camera-video").videoWidth + " × " + $("#camera-video").videoHeight
        : "";
    updateCameraControls();
  },
  onDevices: (devices, currentId) => {
    const select = $("#camera-device");
    select.replaceChildren();
    devices.forEach((device, i) => {
      const option = el("option", null, device.label || "摄像头 " + (i + 1));
      option.value = device.deviceId;
      select.append(option);
    });
    select.value = currentId;
    updateCameraControls();
  },
});

function clearLiveOverlay() {
  if ($("#camera-live-overlay")) $("#camera-live-overlay").replaceChildren();
  if ($("#camera-live-banner")) {
    $("#camera-live-banner").hidden = true;
    $("#camera-live-banner").textContent = "";
  }
}

function renderLiveOverlay(res) {
  const overlay = $("#camera-live-overlay");
  const banner = $("#camera-live-banner");
  if (!overlay || !banner) return;
  overlay.replaceChildren();
  (res.detections || []).forEach((box) => {
    const [x1, y1, x2, y2] = box.bbox;
    const sevCls = severityClass(box.severity);
    const mark = el("div", "detection-box" + (sevCls ? " " + sevCls : ""));
    mark.style.left = x1 * 100 + "%";
    mark.style.top = y1 * 100 + "%";
    mark.style.width = (x2 - x1) * 100 + "%";
    mark.style.height = (y2 - y1) * 100 + "%";
    const displayLabel = box.label_zh || box.label;
    mark.append(
      el(
        "span",
        null,
        (box.severity ? `[${box.severity}] ` : "") +
          displayLabel +
          (box.score !== null && box.score !== undefined
            ? " " + Math.round(box.score * 100) + "%"
            : ""),
      ),
    );
    overlay.append(mark);
  });
  banner.hidden = false;
  banner.className =
    "camera-live-banner " +
    (res.safety_concern ? "urgent" : res.has_fault ? "warn" : "ok");
  banner.textContent =
    (res.safety_concern ? "⚠ 紧急危险 · " : res.has_fault ? "⚠ 疑似机械故障 · " : "✓ 巡检正常 · ") +
    `${res.summary} (${res.elapsed_ms} ms)`;
}

function stopLiveInspection() {
  state.liveInspecting = false;
  state.liveBusy = false;
  if (state.liveTimer) {
    clearTimeout(state.liveTimer);
    state.liveTimer = null;
  }
  clearLiveOverlay();
  updateCameraControls();
}

async function runLiveTick() {
  if (!state.liveInspecting || !state.cameraOpen || camera.phase !== "ready") {
    stopLiveInspection();
    return;
  }
  if (state.liveBusy || state.capturing || state.busy) {
    state.liveTimer = setTimeout(runLiveTick, 1000);
    return;
  }
  state.liveBusy = true;
  try {
    const shot = await camera.capture();
    if (!state.liveInspecting || !state.cameraOpen) return;
    const engine = selectedVisionEngine();
    const form = new FormData();
    form.append("file", shot.file);
    form.append("engine", engine);
    form.append("device_id", state.deviceId || "RB-014");
    const res = await api(
      "/api/vision/live-frame?confidence=" +
        encodeURIComponent($("#threshold").value),
      { method: "POST", body: form },
    );
    if (!state.liveInspecting || !state.cameraOpen) return;
    renderLiveOverlay(res);
    $("#camera-message").textContent =
      `实时机械故障巡检运行中 · ${res.summary}（可随时点击“拍照并检测”定格留证）`;
  } catch (error) {
    if (error.name !== "AbortError" && state.liveInspecting) {
      $("#camera-message").textContent =
        "实时巡检本次识别失败：" + (error.message || "网络异常") + "，稍后自动重试";
    }
  } finally {
    state.liveBusy = false;
    if (state.liveInspecting && state.cameraOpen && camera.phase === "ready") {
      state.liveTimer = setTimeout(runLiveTick, 3500);
    }
  }
}

function startLiveInspection() {
  const engine = selectedVisionEngine();
  if (!engineReady(engine)) {
    toast("当前视觉识别引擎未就绪，无法开启实时巡检", true);
    return;
  }
  if (camera.phase !== "ready") return;
  state.liveInspecting = true;
  updateCameraControls();
  $("#camera-message").textContent =
    "已开启实时机械故障视频巡检（每 3.5 秒自动识别画面故障并叠加定位框）…";
  runLiveTick();
}

function updateCameraControls() {
  const waiting = camera.phase === "requesting";
  const blocked = state.busy || state.capturing;
  const activeReady = engineReady(selectedVisionEngine());
  const automatic = $("#camera-auto-detect").checked && activeReady;
  $("#open-camera").disabled = blocked || waiting;
  $("#open-camera-label").textContent = state.cameraOpen
    ? camera.phase === "error"
      ? "重试摄像头"
      : "摄像头已打开"
    : state.capture?.source === "camera"
      ? "重新拍摄"
      : "打开摄像头";
  $("#open-camera").setAttribute("aria-expanded", String(state.cameraOpen));
  $("#capture-photo").disabled = camera.phase !== "ready" || blocked;
  $("#capture-photo").textContent = state.capturing
    ? "正在拍摄…"
    : automatic
      ? "拍照并检测"
      : "拍摄照片";
  const liveBtn = $("#toggle-live-inspect");
  if (liveBtn) {
    liveBtn.disabled = camera.phase !== "ready" || blocked || !activeReady;
    liveBtn.textContent = state.liveInspecting
      ? "■ 停止实时巡检"
      : "▶ 开启实时机械故障巡检";
    liveBtn.classList.toggle("is-live", state.liveInspecting);
  }
  $("#camera-device").disabled =
    !["ready", "error"].includes(camera.phase) ||
    blocked ||
    $("#camera-device").options.length < 2;
  $("#camera-auto-detect").disabled = blocked;
  $("#image-upload").disabled = blocked;
  if ($("#video-upload")) $("#video-upload").disabled = blocked;
  $("#load-demo").disabled = blocked;
}

function closeCamera() {
  stopLiveInspection();
  state.cameraOpen = false;
  camera.stop();
  $("#camera-panel").hidden = true;
  $("#image-source").hidden = false;
  if (!state.videoFile) $("#drop-zone").hidden = false;
  $("#open-camera").setAttribute("aria-expanded", "false");
  if (state.data) renderModel();
  updateCameraControls();
  adjustImage();
}

$("#toggle-live-inspect")?.addEventListener("click", () => {
  if (state.liveInspecting) {
    stopLiveInspection();
    $("#camera-message").textContent = "已停止实时巡检；可重新开启或点击拍照留证。";
  } else {
    startLiveInspection();
  }
});

$("#open-camera").addEventListener("click", async () => {
  if (state.busy || state.capturing || camera.phase === "requesting") return;
  if (state.cameraOpen && camera.phase === "ready") {
    $("#capture-photo").focus();
    return;
  }
  closeVideoMode(false);
  state.cameraOpen = true;
  $("#camera-panel").hidden = false;
  $("#image-source").hidden = true;
  $("#drop-zone").hidden = true;
  if (state.data) renderModel();
  await camera.connect(
    camera.phase === "error" ? "" : $("#camera-device").value,
  );
});
$("#close-camera").addEventListener("click", closeCamera);
$("#camera-device").addEventListener("change", () => {
  stopLiveInspection();
  camera.connect($("#camera-device").value);
});
$("#camera-auto-detect").addEventListener("change", updateCameraControls);
$("#capture-photo").addEventListener("click", async () => {
  if (state.busy || state.capturing || camera.phase !== "ready") return;
  stopLiveInspection();
  state.capturing = true;
  updateCameraControls();
  const automatic =
    $("#camera-auto-detect").checked && engineReady(selectedVisionEngine());
  try {
    const shot = await camera.capture();
    if (await useFile(shot.file, shot.capture)) {
      if (automatic) await runDetection();
      else toast("照片已拍摄，摄像头已关闭；可重拍或点击运行检测");
    }
  } catch (error) {
    if (error.name !== "AbortError")
      toast(error.message || "拍摄失败，请重试", true);
  } finally {
    state.capturing = false;
    updateCameraControls();
  }
});
navigator.mediaDevices?.addEventListener?.("devicechange", () => {
  if (state.cameraOpen) camera.refreshDevices();
});
window.addEventListener("pagehide", closeCamera);
document.addEventListener("visibilitychange", () => {
  if (document.hidden && state.cameraOpen) closeCamera();
});

const img = $("#evidence-image");
function adjustImage() {
  const wrap = $("#image-wrap");
  if (img.naturalWidth) {
    const available = wrap.parentElement.clientWidth;
    const maxHeight = matchMedia("(max-width:720px)").matches ? Infinity : 470;
    wrap.style.width =
      Math.min(available, (img.naturalWidth * maxHeight) / img.naturalHeight) +
      "px";
  }
}
img.addEventListener("load", adjustImage);
new ResizeObserver(adjustImage).observe($("#drop-zone"));
const plcWorkbench = initPLC({
  api,
  jsonPost,
  el,
  toast,
  formatTime,
  refresh,
  getOrderId: () => state.orderId,
});
const agentWorkbench = initAgent({
  api,
  jsonPost,
  el,
  toast,
  formatTime,
  refresh,
  getOrderId: () => state.orderId,
});
selectView(location.hash.slice(1));
refresh().catch((e) => {
  $("#sidebar-health").textContent = "连接失败";
  toast(e.message, true);
});
