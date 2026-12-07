import { initSecurity } from "./security.js";
await initSecurity();
import { CameraController } from "./camera.js";
import { initPLC } from "./plc.js?v=0.5.0";
import { initAgent } from "./agent.js?v=0.5.0";

("use strict");
const $ = (s) => document.querySelector(s);
const $$ = (s) => [...document.querySelectorAll(s)];
const state = {
  data: null,
  result: null,
  file: null,
  busy: false,
  view: "vision",
  selected: -1,
  capture: null,
  cameraOpen: false,
  capturing: false,
};
const ORDER = "WO-DEMO-014";
const views = {
  agent: [
    "MULTIMODAL AGENT / 统一多模态诊断",
    "让线索汇合，让判断有据",
    "从影像与信号到综合诊断、人工确认和回读验证，在一个任务中闭环。",
    "统一智能体",
  ],
  plc: [
    "PLC DIAGNOSTIC AGENT / 控制系统诊断",
    "从信号异常，走到可验证的修复",
    "关联 PLC、I/O 与机器人握手，用证据排查，用回读验证修复。",
    "PLC 智能体",
  ],
  vision: [
    "VISUAL EVIDENCE / 视觉取证",
    "把现场影像，变成排障线索",
    "拍照或上传图片、定位可见目标，经人工核对后，进入维修流程。",
    "视觉取证",
  ],
  overview: [
    "MAINTENANCE OVERVIEW / 维修概览",
    "让每一次排查，都有记录",
    "从现场观察到人工交接，在同一工作区持续跟进。",
    "工作概览",
  ],
  diagnosis: [
    "DIAGNOSTIC WORKSPACE / 交互排障",
    "先收集事实，再推进判断",
    "保留未知信息，让下一位工程师从已有检查继续。",
    "排障工作台",
  ],
  devices: [
    "DEVICE CONTEXT / 设备档案",
    "先确认设备，再匹配资料",
    "型号、控制器与版本是每一次维修判断的起点。",
    "设备档案",
  ],
  handoff: [
    "WORK ORDER HANDOFF / 工单交接",
    "完整交接，让经验接续",
    "带上已确认的影像、现场观察和待复核事项。",
    "工单交接",
  ],
  knowledge: [
    "KNOWLEDGE SOURCES / 知识资料",
    "让每一条依据，都能核对",
    "查看当前检索资料；合成示例需审核后才能替换为现场知识。",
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
function selectView(name) {
  if (!views[name]) name = "agent";
  if (name !== "agent") agentWorkbench.closeCamera();
  if (name !== "vision") closeCamera();
  state.view = name;
  $$("[data-page]").forEach((x) => (x.hidden = x.dataset.page !== name));
  $$("[data-view]").forEach((x) => {
    x.classList.toggle("active", x.dataset.view === name);
    if (x.dataset.view === name) x.setAttribute("aria-current", "page");
    else x.removeAttribute("aria-current");
  });
  const [eyebrow, title, description, label] = views[name];
  $("#page-eyebrow").textContent = eyebrow;
  $("#page-title").replaceChildren(
    document.createTextNode(title),
    el("span", null, "。"),
  );
  $("#page-description").textContent = description;
  $("#breadcrumb-view").textContent = label;
  if (name === "knowledge") loadKnowledge();
  if (name === "plc") plcWorkbench.load();
  if (name === "agent") agentWorkbench.load();
  history.replaceState(null, "", "#" + name);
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
}
function renderModel() {
  const m = state.data?.vision;
  if (!m) return;
  $("#model-name").textContent = m.model;
  $("#footer-model").textContent = m.ready
    ? "YOLO · CPU 已就绪"
    : "YOLO · 等待配置";
  $("#model-state").textContent = m.ready ? "已就绪" : "未就绪";
  $("#model-state").className = "status " + (m.ready ? "good" : "pending");
  const runBlocked = !m.ready || state.busy || state.cameraOpen;
  $("#run-detection").disabled = runBlocked;
  updateCameraControls();
  // 按钮置灰时给出明确原因，避免"已就绪却点不了"的困惑
  if (!m.ready) {
    $("#run-detection").title = "需要安装 ultralytics 与本地权重";
  } else if (state.cameraOpen) {
    $("#run-detection").title = "请先拍照或关闭摄像头，再运行检测";
  } else if (state.busy) {
    $("#run-detection").title = "正在处理中，请稍候";
  } else {
    $("#run-detection").title = "执行真实本地目标检测（未选图片时使用合成示意图）";
  }
}
function renderData() {
  const d = state.data;
  const obs = d.observations.filter((x) => x.order_id === ORDER);
  const evidence = d.evidence.filter(
    (x) => x.order_id === ORDER && x.confirmed,
  );
  const order = d.orders.find((x) => x.id === ORDER);
  $("#metric-devices").textContent = d.devices.length;
  $("#metric-observations").textContent = obs.length;
  $("#metric-evidence").textContent = evidence.length;
  $("#order-status").textContent = order.status;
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
  const summary = $("#handoff-summary");
  summary.replaceChildren();
  [
    ["设备", "RB-014 · SIM-C6"],
    ["现场状态", "运行与隔离状态待确认"],
    ["已记录观察", obs.length + " 项"],
    ["已确认影像", evidence.length + " 份"],
    ["当前负责人", order.assignee],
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
    detail.append(
      el(
        "strong",
        null,
        x.payload.mode === "illustrative"
          ? "固定演示标注 · 合成影像"
          : x.payload.synthetic
            ? "真实 YOLO · 合成示意图"
            : x.payload.capture?.source === "camera"
              ? "真实 YOLO · 摄像头采集"
              : "真实 YOLO · 上传图片",
      ),
      el("p", null, x.payload.review_note || "未补充文字观察"),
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
  const overview = $("#overview-orders");
  overview.replaceChildren();
  d.orders.forEach((x) => {
    const row = el("div", "order-row");
    const detail = el("div");
    detail.append(
      el("strong", null, x.id + " · " + x.device),
      el("p", null, x.description),
    );
    const badge = el("span", "status pending", x.status);
    const button = el("button", "text-button", "继续处理 →");
    button.addEventListener("click", () => selectView("diagnosis"));
    row.append(detail, badge, button);
    overview.append(row);
  });
  const h = d.handoffs.find((x) => x.order_id === ORDER);
  if (h) {
    $("#assignee").value = h.assignee;
    $("#handoff-note").value = h.note;
    $("#assignee").disabled = true;
    $("#handoff-note").readOnly = true;
  }
  if (h)
    $("#handoff-status").textContent =
      "已保存交接给 " +
      h.assignee +
      " · " +
      formatTime(h.created_at) +
      "；未发送通知。";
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
function imageError(message) {
  toast(message, true);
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
      : "图片已载入；点击“运行 YOLO 检测”开始本地推理",
  );
  return true;
}
$("#image-upload").addEventListener("change", (e) => {
  if (e.target.files[0]) useFile(e.target.files[0]);
  e.target.value = "";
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
  if (e.dataTransfer.files[0]) useFile(e.dataTransfer.files[0]);
});
function setBusy(
  value,
  label = "正在执行本地 YOLO 推理",
  hint = "首次加载模型需要稍候",
) {
  state.busy = value;
  $("#loading-overlay strong").textContent = label;
  $("#loading-overlay>span").textContent = hint;
  $("#loading-overlay").hidden = !value;
  $("#load-demo").disabled = value;
  $("#image-upload").disabled = value;
  $("#threshold").disabled = value;
  $("#attach-evidence").disabled = value;
  renderModel();
  updateCameraControls();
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
      : r.elapsed_ms + " ms · CPU · 阈值 " + r.threshold
    : "尚未检测";
  if (!r) {
    $("#result-notice").textContent =
      "通用模型尚未训练机器人缺陷类别；无检测结果不代表设备正常。";
    return;
  }
  $("#result-notice").textContent = r.notice;
  if (!r.detections.length) {
    $("#detection-results").append(
      el(
        "p",
        "empty-copy",
        "本次未检出通用模型支持的目标。请勿据此判断设备正常；工业缺陷识别需要专用标注和训练。",
      ),
    );
    return;
  }
  r.detections.forEach((box, i) => {
    const [x1, y1, x2, y2] = box.bbox;
    const mark = el(
      "div",
      "detection-box" + (i === state.selected ? " selected" : ""),
    );
    mark.style.left = x1 * 100 + "%";
    mark.style.top = y1 * 100 + "%";
    mark.style.width = (x2 - x1) * 100 + "%";
    mark.style.height = (y2 - y1) * 100 + "%";
    mark.append(
      el(
        "span",
        null,
        box.label +
          (box.score === null ? "" : " " + Math.round(box.score * 100) + "%"),
      ),
    );
    $("#detection-overlay").append(mark);
    const row = el(
      "button",
      "detection-item" + (i === state.selected ? " selected" : ""),
    );
    row.type = "button";
    row.append(
      el("span", null, String(i + 1).padStart(2, "0")),
      el("strong", null, box.label),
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
async function showResult(result) {
  state.result = result;
  renderCaptureDetails(result.capture);
  state.selected = 0;
  $("#evidence-image").src = result.image_url;
  $("#evidence-image").alt = result.synthetic
    ? "合成机器人示意图；" +
      (result.mode === "illustrative" ? "固定演示标注" : "真实 YOLO 推理结果")
    : result.capture?.source === "camera"
      ? "摄像头照片的 YOLO 检测结果"
      : "上传图片的 YOLO 检测结果";
  $("#image-source").textContent =
    result.mode === "illustrative"
      ? "合成影像 · 固定演示标注"
      : result.synthetic
        ? "合成示意图 · 真实 YOLO 推理"
        : result.capture?.source === "camera"
          ? "摄像头采集 · 真实 YOLO 推理"
          : "本机影像 · 真实 YOLO 推理";
  $("#image-source").className =
    "status " + (result.synthetic ? "pending" : "good");
  $("#image-name").textContent = result.synthetic
    ? "robot-demo.png"
    : state.file
      ? state.file.name
      : "检测图片";
  $("#image-size").textContent = result.width + " × " + result.height;
  $("#review-confirm").checked = false;
  $("#evidence-status").textContent = "";
  renderResult();
  await refresh();
}
$("#load-demo").addEventListener("click", async () => {
  if (state.busy) return;
  try {
    closeCamera();
    setBusy(true, "正在载入演示标注", "固定标注，不运行模型");
    await showResult(await jsonPost("/api/vision/demo", {}));
    state.file = null;
    state.capture = null;
    updateCameraControls();
    toast("已载入固定演示框；这不是 YOLO 检测结果");
  } catch (e) {
    toast(e.message, true);
  } finally {
    setBusy(false);
  }
});
async function runDetection() {
  if (state.busy || state.cameraOpen) return;
  try {
    setBusy(true);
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
    if (!state.file) {
      $("#image-source").textContent = "合成示意图 · 已执行真实 YOLO";
      $("#image-source").className = "status pending";
    }
    // 明确反馈结果数，避免 0 目标时用户误以为点击无效
    const count = detectionResult.detections.length;
    toast(
      count > 0
        ? `本地 YOLO 检测完成：检出 ${count} 个目标`
        : "本地 YOLO 检测完成：未检出目标（合成示意图上属正常，详见检测结果区）",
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
    await jsonPost("/api/orders/" + ORDER + "/evidence/" + state.result.id, {
      confirmed: true,
      note: $("#review-note").value,
    });
    await refresh();
    $("#evidence-status").textContent =
      "已关联 " + ORDER + "，刷新后仍可在交接页查看。";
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
    await jsonPost("/api/orders/" + ORDER + "/observations", {
      id: crypto.randomUUID(),
      text,
    });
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
    const result = await jsonPost("/api/orders/" + ORDER + "/handoff", {
      assignee: $("#assignee").value,
      note: $("#handoff-note").value,
    });
    await refresh();
    toast(
      result.already_handed_off
        ? "该工单已有交接记录，未重复创建"
        : "交接记录已保存，未发送通知",
    );
  } catch (e) {
    toast(e.message, true);
  } finally {
    button.disabled = false;
  }
});
$("#export-order").addEventListener("click", () => {
  if (!state.data) return;
  const data = {
    exported_at: new Date().toISOString(),
    mode: "local-development",
    ...state.data,
  };
  const blob = new Blob([JSON.stringify(data, null, 2)], {
    type: "application/json",
  });
  const url = URL.createObjectURL(blob);
  const a = el("a");
  a.href = url;
  a.download = ORDER + "-交接包.json";
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
  toast("已导出本机交接包");
});
let knowledgeLoaded = false;
async function loadKnowledge() {
  if (knowledgeLoaded) return;
  try {
    const data = await api("/api/knowledge");
    const list = $("#knowledge-list");
    list.replaceChildren();
    data.items.forEach((item) => {
      const detail = el("details", "knowledge-item");
      const summary = el("summary");
      summary.append(
        el("span", null, item.name),
        el(
          "span",
          "status neutral",
          item.count === null ? "示例文档" : item.count + " 条示例",
        ),
      );
      detail.append(summary, el("pre", null, item.excerpt));
      list.append(detail);
    });
    knowledgeLoaded = true;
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
    const result = await jsonPost("/api/diagnosis", { description });
    const container = $("#ai-result");
    container.hidden = false;
    container.replaceChildren();
    container.className = "ai-answer";
    const d = result.diagnosis || {};
    container.append(el("h3", null, "候选原因 · 需人工复核"));
    const list = el("ol");
    (d.possible_causes || []).forEach((x) => list.append(el("li", null, x)));
    container.append(list, el("p", "small-note", result.notice));
    const ev = el("details");
    ev.append(el("summary", null, "查看检索引用"));
    (d.evidence || []).forEach((x) =>
      ev.append(el("p", null, x.source_doc + "：" + x.quote)),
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

function updateCameraControls() {
  const waiting = camera.phase === "requesting";
  const blocked = state.busy || state.capturing;
  const automatic =
    $("#camera-auto-detect").checked && state.data?.vision.ready;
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
  $("#camera-device").disabled =
    !["ready", "error"].includes(camera.phase) ||
    blocked ||
    $("#camera-device").options.length < 2;
  $("#camera-auto-detect").disabled = blocked;
  $("#image-upload").disabled = blocked;
  $("#load-demo").disabled = blocked;
}

function closeCamera() {
  state.cameraOpen = false;
  camera.stop();
  $("#camera-panel").hidden = true;
  $("#image-source").hidden = false;
  $("#drop-zone").hidden = false;
  $("#open-camera").setAttribute("aria-expanded", "false");
  if (state.data) renderModel();
  updateCameraControls();
  adjustImage();
}

$("#open-camera").addEventListener("click", async () => {
  if (state.busy || state.capturing || camera.phase === "requesting") return;
  if (state.cameraOpen && camera.phase === "ready") {
    $("#capture-photo").focus();
    return;
  }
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
$("#camera-device").addEventListener("change", () =>
  camera.connect($("#camera-device").value),
);
$("#camera-auto-detect").addEventListener("change", updateCameraControls);
$("#capture-photo").addEventListener("click", async () => {
  if (state.busy || state.capturing || camera.phase !== "ready") return;
  state.capturing = true;
  updateCameraControls();
  const automatic =
    $("#camera-auto-detect").checked && state.data?.vision.ready;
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
const plcWorkbench = initPLC({ api, jsonPost, el, toast, formatTime, refresh });
const agentWorkbench = initAgent({
  api,
  jsonPost,
  el,
  toast,
  formatTime,
  refresh,
});
selectView(location.hash.slice(1));
refresh().catch((e) => {
  $("#sidebar-health").textContent = "连接失败";
  toast(e.message, true);
});
