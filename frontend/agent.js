import { CameraController } from "./camera.js";

export function initAgent({
  api,
  jsonPost,
  el,
  toast,
  formatTime,
  refresh,
  getOrderId = () => "WO-DEMO-014",
}) {
  const $ = (id) => document.getElementById("agent-" + id);
  const currentOrder = () => getOrderId() || "WO-DEMO-014";
  const stages = [
    ["collect", "采集 PLC 与现场观察"],
    ["vision", "纳入影像感知"],
    ["retrieve", "检索知识资料"],
    ["fuse", "融合证据 · 核对冲突"],
    ["enhance", "可选模型增强"],
    ["finalize", "生成可核对报告"],
  ];
  let context = null,
    job = null,
    busy = false,
    pending = null,
    previewURL = null,
    selected = new Set(),
    images = [],
    timer = null,
    loading = false,
    localInputChanged = false;
  function message(text, error = false) {
    $("feedback").textContent = text;
    $("feedback").classList.toggle("error-text", error);
  }
  function fail(error) {
    message(error.message, true);
    toast(error.message, true);
  }
  function controls() {
    const locked = busy || loading;
    $("run").disabled = locked || !context;
    $("run").textContent = busy ? "正在运行统一诊断…" : "运行统一诊断 →";
    for (const id of [
      "scenario",
      "gate",
      "description",
      "model",
      "reviewed",
      "file",
      "demo",
      "open-camera",
      "remove-pending",
      "detect-image",
    ])
      $(id).disabled = locked;
    $("reviewed").disabled = locked || !!pending;
    $("send-images").disabled = locked || !$("model").checked;
    $("history")
      .querySelectorAll("button")
      .forEach((b) => (b.disabled = locked));
    $("images")
      .querySelectorAll("input")
      .forEach((input) => (input.disabled = locked));
    const repair = job?.result?.repair,
      action = repair?.action;
    const stale =
      job?.result &&
      context &&
      job.result.plc.revision !== context.plc.plant.revision;
    const expired =
      job?.result &&
      Date.now() - Date.parse(job.result.plc.created_at) > 300000;
    const can =
      !!repair?.allowed &&
      !busy &&
      !action &&
      !stale &&
      !expired &&
      !localInputChanged;
    $("approve").disabled = !can;
    $("execute").disabled = !can || !$("approve").checked;
    $("rollback").disabled =
      busy ||
      !action ||
      action.rolled_back ||
      action.applied_revision !== context?.plc.plant.revision;
    if (repair)
      $("repair-note").textContent = action
        ? action.rolled_back
          ? "已恢复执行前配置；再次修复请重新诊断。"
          : "修复已完成，请查看回读验证。"
        : localInputChanged
          ? "输入已变化，请重新运行统一诊断。"
          : stale
            ? "PLC 版本已变化，请重新运行统一诊断。"
            : expired
              ? "方案超过 5 分钟，请重新运行统一诊断。"
              : repair.blockers.length
                ? repair.blockers.join(" ")
                : "方案有效期 5 分钟；执行前备份、执行后回读，验证失败自动恢复。";
  }
  function changed() {
    localInputChanged = true;
    $("approve").checked = false;
    controls();
  }
  function renderImages() {
    $("images").replaceChildren();
    images.forEach((image) => {
      const card = el("div", "agent-image-card");
      const picture = el("img");
      picture.src = image.payload.image_url;
      picture.alt = image.payload.synthetic ? "合成流程示意图" : "现场影像";
      const label = el("label", "agent-check");
      const check = el("input");
      check.type = "checkbox";
      check.checked = selected.has(image.id);
      check.addEventListener("change", () => {
        check.checked ? selected.add(image.id) : selected.delete(image.id);
        $("reviewed").checked = false;
        changed();
        renderImageCount();
      });
      label.append(
        check,
        el(
          "span",
          null,
          (image.payload.mode === "illustrative"
            ? "示例 · 固定标注"
            : image.payload.mode === "industrial_fusion"
              ? "工业融合 · " + image.payload.detections.length + " 处异常"
              : image.payload.mode === "patchcore_ssim"
                ? "PatchCore+SSIM · " + image.payload.detections.length + " 处热点"
                : "机械故障 AI · " + image.payload.detections.length + " 处故障") +
            " / " +
            (image.confirmed ? "已核对" : "待核对"),
        ),
      );
      const boxes = el("div", "agent-image-preview");
      boxes.append(picture);
      image.payload.detections.forEach((d) => {
        const box = el("span", "agent-box");
        box.style.left = d.bbox[0] * 100 + "%";
        box.style.top = d.bbox[1] * 100 + "%";
        box.style.width = (d.bbox[2] - d.bbox[0]) * 100 + "%";
        box.style.height = (d.bbox[3] - d.bbox[1]) * 100 + "%";
        box.title = d.label;
        boxes.append(box);
      });
      card.append(boxes, label);
      $("images").append(card);
    });
    renderImageCount();
  }
  function renderImageCount() {
    $("image-count").textContent =
      selected.size + " 份已选" + (pending ? " + 1 张待检测" : "");
  }
  function renderHistory() {
    $("history").replaceChildren();
    if (!context.history.length)
      $("history").append(el("p", "small-note", "尚无统一诊断记录"));
    context.history.forEach((item) => {
      const b = el(
        "button",
        "agent-history-item",
        formatTime(item.created_at) +
          " · " +
          ({
            completed: "已完成",
            failed: "未完成",
            queued: "排队中",
            running: "运行中",
          }[item.status] || item.status),
      );
      b.disabled = busy;
      b.addEventListener("click", async () => {
        try {
          job = await api("/api/agent/runs/" + item.id);
          restoreJobInputs();
          renderJob();
          if (["queued", "running"].includes(job.status)) await poll();
        } catch (e) {
          fail(e);
        }
      });
      $("history").append(b);
    });
  }
  async function readContext() {
    context = await api(
      "/api/agent/context?order_id=" + encodeURIComponent(currentOrder()),
    );
    $("scenario").replaceChildren();
    context.plc.scenarios.forEach((s) => {
      const o = el("option", null, s.name);
      o.value = s.id;
      $("scenario").append(o);
    });
    $("scenario").value = context.plc.plant.scenario;
    $("context-note").textContent =
      "PLC v" +
      context.plc.plant.revision +
      " · " +
      context.observations.length +
      " 条人工观察 · " +
      context.images.length +
      " 份工单影像。切换场景将在运行时载入。";
    $("model-note").textContent =
      "默认在本机融合证据。文本模型" +
      (context.capabilities.text_model ? "已配置" : "未配置") +
      "；原图模型" +
      (context.capabilities.vision_model ? "已配置" : "未配置") +
      "。调用失败保留本地结果。";
    const map = new Map(images.map((x) => [x.id, x]));
    context.images.forEach((x) => map.set(x.id, x));
    images = [...map.values()];
    renderImages();
    renderHistory();
    controls();
  }
  function restoreJobInputs() {
    if (!job) return;
    clearPending();
    const request = job.request;
    $("description").value = request.description;
    $("gate").value = request.gate_state;
    $("model").checked = request.mode === "model";
    $("send-images").checked = request.send_images;
    // The scenario selector always shows the current twin, not an old PLC snapshot.
    selected = new Set(job.context.images.map((x) => x.id));
    const map = new Map(images.map((x) => [x.id, x]));
    job.context.images.forEach((x) => {
      if (!map.has(x.id)) map.set(x.id, x);
    });
    images = [...map.values()];
    $("reviewed").checked =
      job.context.images.length > 0 &&
      job.context.images.every((x) => x.confirmed);
    $("approve").checked = false;
    localInputChanged = false;
    renderImages();
    controls();
  }
  async function load() {
    if (loading || busy) return;
    loading = true;
    controls();
    try {
      await readContext();
      if (!job && context.history.length) {
        job = await api("/api/agent/runs/" + context.history[0].id);
        restoreJobInputs();
        renderJob();
        if (["queued", "running"].includes(job.status)) await poll();
      } else renderProgress();
      if (job?.status === "completed")
        message("已载入最近的统一诊断报告；可继续核对或重新运行。");
      if (!job) message("服务已就绪。补充现场信息后运行统一诊断。");
    } catch (e) {
      fail(e);
    } finally {
      loading = false;
      controls();
    }
  }
  function renderProgress() {
    $("progress").replaceChildren();
    const events = job?.events || [];
    stages.forEach(([id, title]) => {
      const event = [...events].reverse().find((e) => e.node === id);
      const skipped = id === "enhance" && job?.request.mode === "local";
      const row = el("div", "agent-step " + (event?.status || ""));
      row.append(
        el(
          "span",
          "agent-step-icon",
          event?.status === "completed"
            ? "✓"
            : event?.status === "running"
              ? "◌"
              : skipped
                ? "–"
                : "○",
        ),
      );
      const body = el("div");
      body.append(
        el("strong", null, title),
        el(
          "small",
          null,
          event?.detail ||
            (event?.status === "running"
              ? "工具正在执行…"
              : skipped
                ? "本地模式 · 跳过外部模型"
                : "等待执行"),
        ),
      );
      row.append(body);
      if (event?.elapsed_ms !== undefined)
        row.append(el("span", "caption", event.elapsed_ms + " ms"));
      $("progress").append(row);
    });
    $("job-status").textContent =
      {
        completed: "报告已生成",
        failed: "任务未完成",
        queued: "任务已提交",
        running: "运行中",
      }[job?.status] || "待运行";
  }
  function refs(container, ids) {
    const row = el("div", "agent-refs");
    ids.forEach((id) => {
      const b = el("button", "agent-ref", id);
      b.addEventListener("click", () => {
        const target = document.getElementById("agent-source-" + id);
        if (target) {
          target.open = true;
          target.scrollIntoView({ behavior: "smooth", block: "center" });
          target.focus();
        }
      });
      row.append(b);
    });
    container.append(row);
  }
  function renderJob() {
    renderProgress();
    const result = job?.result;
    $("result").hidden = !result;
    $("empty").hidden = !!result;
    if (!result) {
      if (job?.status === "failed") message(job.error, true);
      return;
    }
    $("summary").textContent = result.summary;
    $("source-count").textContent = result.sources.length + " 条可追溯证据";
    $("conflicts").replaceChildren();
    result.conflicts.forEach((c) => {
      const box = el("div", "agent-conflict");
      box.append(el("strong", null, c.title), el("p", null, c.detail));
      refs(box, c.evidence_ids);
      $("conflicts").append(box);
    });
    $("candidates").replaceChildren();
    result.candidates.forEach((c) => {
      const card = el("div", "agent-candidate");
      card.append(
        el("h3", null, c.title),
        el("p", null, c.reason),
        el("p", "small-note", "下一步：" + c.next_check),
      );
      refs(card, c.evidence_ids);
      $("candidates").append(card);
    });
    const partsBox = $("recommended-parts");
    if (partsBox) {
      partsBox.replaceChildren();
      const parts = result.recommended_parts || [];
      if (parts.length) {
        const card = el("div", "agent-model-result");
        card.append(el("h3", null, "适配本机的库存备件参考"));
        parts.forEach((p) => {
          card.append(
            el(
              "p",
              "small-note",
              `${p.sku} · ${p.name}（库存 ${p.stock_qty} ${p.unit}${p.is_low_stock ? " · ⚠低库存" : ""} · 货位 ${p.location || "待登记"}）`,
            ),
          );
        });
        partsBox.append(card);
      }
    }
    $("enhancement").replaceChildren();
    const enhancement = result.enhancement;
    if (enhancement.text) {
      const card = el("div", "agent-model-result");
      card.append(
        el("h3", null, "模型候选解释 · 需人工复核"),
        el("p", null, enhancement.text.summary),
      );
      enhancement.text.claims.forEach((c) => {
        const block = el("div");
        block.append(el("strong", null, c.title), el("p", null, c.reason));
        refs(block, c.evidence_ids);
        card.append(block);
      });
      enhancement.text.questions.forEach((q) =>
        card.append(el("p", "small-note", "待补充：" + q)),
      );
      $("enhancement").append(card);
    }
    if (enhancement.images) {
      enhancement.images.findings.forEach((f) => {
        const card = el("div", "agent-model-result");
        card.append(
          el("strong", null, "原图模型观察 · 待复核"),
          el("p", null, f.description),
        );
        refs(card, [f.image_id]);
        $("enhancement").append(card);
      });
    }
    enhancement.notice.forEach((n) =>
      $("enhancement").append(el("p", "agent-feedback", n)),
    );
    $("missing").replaceChildren();
    [...result.missing, ...result.limitations].forEach((text) =>
      $("missing").append(el("p", "small-note", text)),
    );
    $("sources").replaceChildren();
    result.sources.forEach((s) => {
      const d = el("details", "agent-source");
      d.id = "agent-source-" + s.id;
      d.tabIndex = -1;
      const summary = el("summary");
      summary.append(
        el("b", "agent-source-id", s.id),
        el("span", null, s.title),
        el(
          "small",
          null,
          s.kind === "model_observation"
            ? "模型观察 · 待复核"
            : s.synthetic
              ? "仿真 / 样例"
              : s.quality === "reviewed"
                ? "已核对"
                : s.kind === "vision"
                  ? "待核对"
                  : "人工报告",
        ),
      );
      d.append(summary);
      if (s.image_url) {
        const img = el("img");
        img.src = s.image_url;
        img.alt = s.title;
        img.loading = "lazy";
        d.append(img);
      }
      d.append(el("pre", null, s.text));
      if (s.evidence_ids) refs(d, s.evidence_ids);
      $("sources").append(d);
    });
    $("plan").replaceChildren();
    const repair = result.repair;
    if (repair.plan) {
      repair.plan.changes.forEach((c) => {
        const row = el("div", "agent-change");
        row.append(
          el("strong", null, c.label),
          el("span", "agent-before", String(c.before)),
          el("span", null, "→"),
          el("span", "agent-after", String(c.after)),
        );
        $("plan").append(row);
      });
    } else
      $("plan").append(
        el("p", "small-note", "当前报告没有可自动执行的配置修复。"),
      );
    const action = repair.action;
    $("validation").replaceChildren();
    $("rollback").hidden = !action || action.rolled_back;
    if (action) {
      const p = el("div", "agent-validation");
      p.append(
        el(
          "strong",
          null,
          action.rolled_back
            ? "已恢复执行前备份"
            : action.status === "verified"
              ? "回读验证通过"
              : "验证未通过，已自动恢复",
        ),
        el(
          "p",
          null,
          "RobotAck=" +
            action.validation.observation.robot_ack +
            " · 仿真版本 " +
            action.applied_revision,
        ),
        el("p", "small-note", "备份编号：" + action.id),
      );
      if (action.rolled_back)
        p.append(
          el(
            "p",
            null,
            "恢复后 RobotAck=" + action.rollback_observation?.robot_ack,
          ),
        );
      $("validation").append(p);
    }
    controls();
  }
  async function poll() {
    busy = true;
    controls();
    try {
      while (job && ["queued", "running"].includes(job.status)) {
        await new Promise((r) => setTimeout(r, 400));
        job = await api("/api/agent/runs/" + job.id);
        renderJob();
      }
      if (job.status === "completed")
        message(
          "统一报告已生成：" +
            job.result.sources.length +
            " 条证据，" +
            job.result.conflicts.length +
            " 项冲突。",
        );
      else message(job.error, true);
      await readContext();
    } finally {
      busy = false;
      controls();
    }
  }
  function addImage(payload) {
    const image = { id: payload.id, payload, confirmed: false };
    images = [image, ...images.filter((x) => x.id !== payload.id)];
    selected.add(payload.id);
    $("reviewed").checked = false;
    renderImages();
    changed();
  }
  function clearPending() {
    if (previewURL) URL.revokeObjectURL(previewURL);
    previewURL = null;
    pending = null;
    $("pending").hidden = true;
    renderImageCount();
  }
  function useFile(file, capture = null) {
    if (
      !file ||
      !["image/jpeg", "image/png", "image/webp"].includes(file.type) ||
      file.size > 10 * 1024 * 1024
    )
      throw Error("请选择 10 MB 以内的 JPG、PNG 或 WebP 图片");
    clearPending();
    pending = { file, capture };
    previewURL = URL.createObjectURL(file);
    $("pending-image").src = previewURL;
    $("pending").hidden = false;
    $("pending-note").textContent =
      file.name + " · 尚未检测，运行统一诊断时执行 PatchCore+SSIM 工业检测";
    $("reviewed").checked = false;
    changed();
    renderImageCount();
  }
  const camera = new CameraController($("video"), {
    onStatus: ({ phase, message: note }) => {
      $("camera-note").textContent = note;
      $("capture").disabled = phase !== "ready" || busy;
    },
    onDevices: (devices, current) => {
      $("camera-device").replaceChildren();
      devices.forEach((d, i) => {
        const o = el("option", null, d.label || "摄像头 " + (i + 1));
        o.value = d.deviceId;
        $("camera-device").append(o);
      });
      $("camera-device").value = current;
    },
  });
  function closeCamera() {
    camera.stop();
    $("camera").hidden = true;
  }
  $("open-camera").addEventListener("click", async () => {
    $("camera").hidden = false;
    await camera.connect();
  });
  $("close-camera").addEventListener("click", closeCamera);
  $("camera-device").addEventListener("change", () =>
    camera.connect($("camera-device").value),
  );
  $("capture").addEventListener("click", async () => {
    try {
      const shot = await camera.capture();
      useFile(shot.file, shot.capture);
      closeCamera();
      message("照片已拍摄，摄像头已关闭。运行诊断时进行本地检测。");
    } catch (e) {
      fail(e);
    }
  });
  $("file").addEventListener("change", () => {
    try {
      useFile($("file").files[0]);
    } catch (e) {
      fail(e);
    } finally {
      $("file").value = "";
    }
  });
  $("remove-pending").addEventListener("click", () => {
    clearPending();
    changed();
  });
  $("demo").addEventListener("click", async () => {
    busy = true;
    controls();
    try {
      addImage(await jsonPost("/api/vision/demo", {}));
      message("已加入合成示例及固定标注。请核对并勾选图片确认，然后运行。");
    } catch (e) {
      fail(e);
    } finally {
      busy = false;
      controls();
    }
  });
  for (const id of [
    "description",
    "scenario",
    "gate",
    "model",
    "send-images",
    "reviewed",
  ])
    $(id).addEventListener("change", changed);
  $("description").addEventListener("input", changed);
  $("model").addEventListener("change", () => {
    if (!$("model").checked) $("send-images").checked = false;
    controls();
  });
  async function detectPending() {
    message("正在执行 PatchCore + ORB/SSIM 工业异常检测…");
    const form = new FormData();
    form.append("file", pending.file);
    form.append("synthetic", "false");
    form.append("capture_source", pending.capture?.source || "upload");
    if (pending.capture) {
      form.append("captured_at", pending.capture.captured_at);
      form.append("camera_label", pending.capture.device_label || "");
    }
    addImage(await api("/api/vision/detect", { method: "POST", body: form }));
    clearPending();
    // A newly produced detection has never been reviewed by a human.
    $("reviewed").checked = false;
  }
  $("detect-image").addEventListener("click", async () => {
    if (!pending || busy) return;
    busy = true;
    controls();
    try {
      closeCamera();
      await detectPending();
      message("本地检测已完成。请核对新检测框并勾选确认，再运行统一诊断。");
    } catch (e) {
      fail(e);
    } finally {
      busy = false;
      controls();
    }
  });
  $("run").addEventListener("click", async () => {
    if (busy) return;
    const description = $("description").value.trim();
    if (description.length < 3)
      return message("请补充至少 3 个字符的故障现象。", true);
    busy = true;
    $("job-status").textContent = "任务已提交";
    controls();
    $("approve").checked = false;
    try {
      closeCamera();
      if (pending) await detectPending();
      if ($("reviewed").checked) {
        for (const id of selected) {
          const image = images.find((x) => x.id === id);
          if (!image.confirmed) {
            await jsonPost(
              "/api/orders/" +
                encodeURIComponent(currentOrder()) +
                "/evidence/" +
                id,
              {
                confirmed: true,
                note: "统一智能体任务中人工核对影像；不确认根因。",
              },
            );
            image.confirmed = true;
          }
        }
      }
      const current = await api("/api/plc/state");
      if ($("scenario").value !== current.plant.scenario) {
        await jsonPost("/api/plc/scenario", {
          scenario: $("scenario").value,
          expected_revision: current.plant.revision,
        });
      }
      const fresh = await api("/api/plc/state");
      message("任务已提交，正在汇集证据…");
      job = await jsonPost("/api/agent/runs", {
        request_id: crypto.randomUUID(),
        order_id: currentOrder(),
        description,
        expected_plc_revision: fresh.plant.revision,
        evidence_ids: [...selected],
        include_order_images: false,
        gate_state: $("gate").value,
        mode: $("model").checked ? "model" : "local",
        send_images: $("send-images").checked,
      });
      localInputChanged = false;
      renderJob();
      await poll();
    } catch (e) {
      fail(e);
    } finally {
      busy = false;
      renderImages();
      controls();
    }
  });
  $("approve").addEventListener("change", controls);
  $("execute").addEventListener("click", async () => {
    if (busy || !$("approve").checked) return;
    busy = true;
    controls();
    try {
      job = await jsonPost("/api/agent/runs/" + job.id + "/execute", {
        approved: true,
        expected_revision: job.result.plc.revision,
      });
      $("approve").checked = false;
      await readContext();
      renderJob();
      message(
        job.result.repair.action.status === "verified"
          ? "仿真修复已执行，回读验证通过。"
          : "回读验证未通过，已自动恢复。",
      );
      await refresh();
    } catch (e) {
      fail(e);
    } finally {
      busy = false;
      controls();
    }
  });
  $("rollback").addEventListener("click", async () => {
    busy = true;
    controls();
    try {
      job = await jsonPost("/api/agent/runs/" + job.id + "/rollback", {
        approved: true,
        expected_revision: context.plc.plant.revision,
      });
      await readContext();
      renderJob();
      message("已恢复本次执行前配置备份。");
    } catch (e) {
      fail(e);
    } finally {
      busy = false;
      controls();
    }
  });
  $("attach").addEventListener("click", async () => {
    try {
      await jsonPost("/api/agent/runs/" + job.id + "/attach", {});
      await refresh();
      message("统一报告已保存到当前工单。");
    } catch (e) {
      fail(e);
    }
  });
  $("export").addEventListener("click", () => {
    if (!job) return;
    const url = URL.createObjectURL(
      new Blob([JSON.stringify(job, null, 2)], { type: "application/json" }),
    );
    const a = el("a");
    a.href = url;
    a.download = "多模态诊断-" + job.id + ".json";
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
  $("refresh").addEventListener("click", load);
  timer = setInterval(controls, 1000);
  window.addEventListener("pagehide", () => {
    closeCamera();
    clearInterval(timer);
    clearPending();
  });
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) closeCamera();
  });
  function resetForOrder() {
    job = null;
    images = [];
    selected = new Set();
    clearPending();
    localInputChanged = false;
    $("approve").checked = false;
    $("reviewed").checked = false;
    $("result").hidden = true;
    $("empty").hidden = false;
    renderImages();
    renderProgress();
    load();
  }
  renderProgress();
  return { load, closeCamera, resetForOrder };
}
