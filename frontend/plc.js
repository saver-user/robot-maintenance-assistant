// Tool-driven, offline PLC twin. All displayed telemetry is explicitly simulated.
export function initPLC({
  api,
  jsonPost,
  el,
  toast,
  formatTime,
  refresh,
  getOrderId = () => "WO-DEMO-014",
}) {
  const $ = (id) => document.getElementById(id);
  const currentOrder = () => getOrderId() || "WO-DEMO-014";
  let data = null;
  let report = null;
  let busy = false;
  let activeButton = null;
  const fields = [
    "plc-scenario",
    "plc-inject",
    "plc-diagnose",
    "plc-execute",
    "plc-approve",
    "plc-export",
    "plc-attach",
  ];
  const value = (v) =>
    v === null || v === undefined
      ? "未知"
      : typeof v === "boolean"
        ? v
          ? "true"
          : "false"
        : String(v);
  function message(text, error = false) {
    $("plc-message").textContent = text;
    $("plc-message").classList.toggle("error", error);
    $("plc-action-feedback").textContent = text;
    $("plc-action-feedback").classList.toggle("error", error);
    $("plc-action-feedback").classList.toggle("working", busy && !error);
  }
  function expired() {
    return report && Date.now() - Date.parse(report.created_at) > 300000;
  }
  function pendingScenario() {
    return data && $("plc-scenario").value !== data.plant.scenario;
  }
  function actionable() {
    return (
      report?.plan &&
      !expired() &&
      !pendingScenario() &&
      report.revision === data?.plant.revision &&
      !data.actions.some((a) => a.run_id === report.id)
    );
  }
  function controls() {
    fields.forEach((id) => ($(id).disabled = busy || !data));
    $("plc-approve").disabled = busy || !actionable();
    $("plc-execute").disabled =
      busy || !actionable() || !$("plc-approve").checked;
    $("plc-attach").disabled = busy || !report;
    $("plc-diagnose").textContent =
      activeButton === "plc-diagnose"
        ? "正在诊断…"
        : pendingScenario()
          ? "载入并诊断 →"
          : "运行诊断 →";
    $("plc-inject").textContent =
      activeButton === "plc-inject" ? "载入中…" : "载入场景";
    $("plc-execute").textContent =
      activeButton === "plc-execute" ? "执行并回读中…" : "确认并执行仿真修复 →";
    let hint;
    if (busy) hint = "正在处理，请等待当前操作完成。";
    else if (!data || !report) hint = "先点击“运行诊断”，生成本次修复方案。";
    else if (
      data.actions.some(
        (a) =>
          a.applied_revision === data.plant.revision &&
          a.status === "verified" &&
          !a.rolled_back,
      )
    )
      hint = "修复已通过回读验证；可查看验证结果、恢复备份或重新诊断。";
    else if (pendingScenario()) hint = "选择了新情景，请先点击“载入并诊断”。";
    else if (report.revision !== data.plant.revision)
      hint = "当前状态已经变化，请重新运行诊断。";
    else if (!report.plan) hint = "本次没有可执行的配置修改；请查看检查建议。";
    else if (data.actions.some((a) => a.run_id === report.id))
      hint = "此方案已执行，请查看回读和修复记录。";
    else if (expired()) hint = "方案已超过 5 分钟，请重新运行诊断。";
    else if (!$("plc-approve").checked)
      hint = "下一步：勾选上方核对框，修复按钮才会启用。";
    else hint = "已确认，可点击上方按钮执行仿真修复。";
    $("plc-execute-hint").textContent = hint;
    $("plc-execute").title = hint;
    document.querySelectorAll("[data-plc-rollback]").forEach((button) => {
      button.disabled =
        busy || Number(button.dataset.revision) !== data?.plant.revision;
    });
  }
  async function operate(action, pending, buttonId = null) {
    if (busy) return;
    busy = true;
    activeButton = buttonId;
    controls();
    message(pending);
    try {
      const result = await action();
      data = await api("/api/plc/state");
      render();
      message(result || "仿真状态已更新。");
      if (buttonId) toast(result || "操作已完成");
    } catch (error) {
      message(error.message, true);
      toast(error.message, true);
      // Refresh revisions after conflicts so an obsolete plan cannot stay actionable.
      try {
        data = await api("/api/plc/state");
        render();
      } catch {
        /* original error stays visible */
      }
    } finally {
      busy = false;
      activeButton = null;
      $("plc-action-feedback").classList.remove("working");
      controls();
    }
  }
  async function load() {
    await operate(
      async () =>
        "已载入本地仿真状态。选择情景后点击运行诊断；数据不会自动轮询。",
      "读取仿真状态…",
    );
  }
  function renderNode(icon, title, subtitle, status, tone) {
    const node = el(
      "div",
      "plc-node " +
        (tone === "pending" ? "warning" : tone === "neutral" ? "unknown" : ""),
    );
    node.append(
      el("span", "plc-node-icon", icon),
      el("strong", null, title),
      el("small", null, subtitle),
      el("span", "status " + tone, status),
    );
    return node;
  }
  function render() {
    const p = data.plant;
    const o = data.observation;
    report =
      data.runs.find((r) => r.revision === p.revision) || data.runs[0] || null;
    $("plc-approve").checked = false;
    $("plc-revision").textContent = "仿真状态 v" + p.revision;
    const scenarios = $("plc-scenario");
    scenarios.replaceChildren(
      ...data.scenarios.map((s) => {
        const option = el("option", null, s.name);
        option.value = s.id;
        return option;
      }),
    );
    scenarios.value = p.scenario;
    describeScenario();
    const known = o.quality === "good";
    $("plc-topology").replaceChildren(
      renderNode(
        "PLC",
        "仿真控制器",
        "SIM-PLC / 维护模式",
        known ? (p.heartbeat_frozen ? "心跳冻结" : "心跳变化") : "状态未知",
        !known ? "neutral" : p.heartbeat_frozen ? "pending" : "good",
      ),
      renderNode(
        "I/O",
        "远程 I/O",
        "SIM-IO / 输入点表",
        !known ? "状态未知" : o.module_online ? "模块在线" : "模块离线",
        !known ? "neutral" : o.module_online ? "good" : "pending",
      ),
      renderNode(
        "ROBOT",
        "机器人控制器",
        "RB-014 / 虚拟握手",
        o.robot_ack === null ? "应答未知" : o.robot_ack ? "握手应答" : "未应答",
        o.robot_ack === null ? "neutral" : o.robot_ack ? "good" : "pending",
      ),
    );
    const metrics = [
      [
        "仿真扫描周期",
        o.scan_ms === null ? "未知" : o.scan_ms + " ms",
        "质量：" + o.quality,
      ],
      [
        "采样心跳计数",
        o.samples.map((s) => value(s.heartbeat)).join(" / "),
        "虚拟时间 0 / 500 / 1000 ms",
      ],
      [
        "安全门联锁",
        o.safety_closed === null ? "未知" : o.safety_closed ? "闭合" : "断开",
        "RobotReady = " + value(o.configured_ready),
      ],
    ];
    $("plc-telemetry").replaceChildren(
      ...metrics.map(([label, val, note]) => {
        const item = el("div");
        item.append(
          el("small", null, label),
          el("strong", null, val),
          el("p", null, note),
        );
        return item;
      }),
    );
    renderReport();
    renderAudit();
    renderValidation();
    renderOutcome();
    controls();
    $("plc-samples").textContent = JSON.stringify(
      { baseline: data.baseline, config: p.config, observation: o },
      null,
      2,
    );
  }
  function describeScenario() {
    const scenario = data?.scenarios.find(
      (s) => s.id === $("plc-scenario").value,
    );
    $("plc-scenario-description").textContent =
      (pendingScenario()
        ? "尚未载入此情景。点击“载入并诊断”即可切换并分析。 "
        : "当前已载入：") + (scenario?.description || "");
    if (pendingScenario()) $("plc-approve").checked = false;
    controls();
  }
  function renderOutcome() {
    const box = $("plc-outcome");
    box.replaceChildren();
    box.hidden = !report;
    if (!report) return;
    const fresh = report.revision === data.plant.revision;
    const verified = data.actions.find(
      (a) =>
        a.applied_revision === data.plant.revision &&
        !a.rolled_back &&
        a.status === "verified",
    );
    let heading = verified
      ? "修复完成 · 回读验证通过"
      : fresh
        ? "诊断完成 · " + report.summary
        : "状态已变化 · 请重新诊断";
    box.append(
      el("strong", null, heading),
      el(
        "p",
        null,
        "诊断 #" +
          report.id.slice(0, 8) +
          " · 状态 v" +
          report.revision +
          " · " +
          formatTime(report.created_at),
      ),
    );
    const buttons = el("div", "action-row");
    const evidence = el("button", "text-button", "查看诊断依据 ↓");
    evidence.addEventListener("click", () =>
      $("plc-findings").scrollIntoView({ block: "center", behavior: "smooth" }),
    );
    buttons.append(evidence);
    if ((fresh && report.plan) || verified) {
      const next = el(
        "button",
        "text-button",
        verified ? "查看回读验证 →" : "下一步：核对修复方案 →",
      );
      next.addEventListener("click", () => {
        const target = verified ? $("plc-validation") : $("plc-approve");
        target.scrollIntoView({ block: "center", behavior: "smooth" });
        if (!verified) target.focus({ preventScroll: true });
      });
      buttons.append(next);
    }
    box.append(buttons);
  }
  function renderReport() {
    const trace = $("plc-trace");
    const findings = $("plc-findings");
    const plan = $("plc-plan");
    trace.replaceChildren();
    findings.replaceChildren();
    plan.replaceChildren();
    if (!report) {
      trace.append(
        el("p", "empty-copy", "点击运行诊断，查看工具检查步骤与依据。"),
      );
      findings.append(el("p", "empty-copy", "等待一次诊断。"));
      plan.append(
        el("p", "empty-copy", "诊断后生成修复差异、前置条件和预演结果。"),
      );
      $("plc-report-version").textContent = "等待采样";
      return;
    }
    const stale = report.revision !== data.plant.revision;
    $("plc-report-version").textContent =
      "诊断 v" + report.revision + " · " + formatTime(report.created_at);
    if (stale)
      trace.append(
        el(
          "p",
          "plc-past",
          "以下为历史诊断 v" +
            report.revision +
            "。当前状态为 v" +
            data.plant.revision +
            "，可重新运行诊断。",
        ),
      );
    report.trace.forEach((step, i) => {
      const row = el("div", "plc-step");
      const text = el("div");
      text.append(el("strong", null, step.tool), el("p", null, step.result));
      row.append(el("b", null, String(i + 1).padStart(2, "0")), text);
      trace.append(row);
    });
    if (!report.findings.length)
      findings.append(el("p", "small-note", report.summary));
    report.findings.forEach((f) => {
      const row = el("article", "plc-finding");
      const title = el("h3", null, f.title);
      title.append(
        el(
          "span",
          "status " + (f.repairable ? "good" : "pending"),
          f.repairable ? "仿真可修复" : "需要检查",
        ),
      );
      row.append(
        el("code", null, f.code),
        title,
        el("p", null, "证据：" + f.evidence),
        el("p", null, "建议：" + f.advice),
      );
      findings.append(row);
    });
    if (!report.plan) {
      plan.append(
        el(
          "h3",
          null,
          report.findings.length ? "当前异常需要检查" : "无需配置修复",
        ),
        el(
          "p",
          "small-note",
          "本次诊断没有生成允许执行的配置修改。可参考证据和检查建议继续排查。",
        ),
      );
      return;
    }
    if (stale)
      plan.append(
        el(
          "p",
          "plc-past",
          "历史方案；执行入口已关闭。请查看下方回读结果或重新诊断。",
        ),
      );
    plan.append(
      el("h3", null, "恢复已审核仿真基线"),
      el("p", "small-note", report.plan.scope),
    );
    const diff = el("div", "plc-diff");
    const head = el("div", "plc-diff-head");
    head.append(el("span", null, "修改项"), el("span", null, "当前 → 目标"));
    diff.append(head);
    report.plan.changes.forEach((change) => {
      const row = el("div", "plc-change");
      const vals = el("p");
      vals.append(
        el("del", null, value(change.before)),
        el("span", null, "→"),
        el("ins", null, value(change.after)),
      );
      row.append(el("strong", null, change.label), vals);
      diff.append(row);
    });
    const list = el("ul", "plc-preconditions");
    report.plan.preconditions.forEach((text) =>
      list.append(el("li", null, text)),
    );
    const pred = report.plan.predicted;
    plan.append(
      diff,
      el("strong", "small-note", "执行前置条件"),
      list,
      el(
        "p",
        "plc-prediction",
        "预演：RobotAck " +
          value(pred.before.robot_ack) +
          " → " +
          value(pred.after.robot_ack) +
          "；通信报警 " +
          value(pred.before.communication_alarm) +
          " → " +
          value(pred.after.communication_alarm),
      ),
      el(
        "p",
        "small-note",
        "方案有效期 5 分钟。执行前备份、校验版本，执行后回读；验证失败自动恢复。",
      ),
    );
  }
  function renderValidation() {
    const box = $("plc-validation");
    box.replaceChildren();
    const action = data.actions.find(
      (a) => a.applied_revision === data.plant.revision && !a.rolled_back,
    );
    if (!action) return;
    const v = action.validation.observation;
    const card = el("div", "plc-verified");
    card.append(
      el("strong", null, "✓ 仿真修复已通过回读验证"),
      el(
        "p",
        null,
        "RobotReady=" +
          value(v.configured_ready) +
          " · RobotAck=" +
          value(v.robot_ack),
      ),
      el(
        "p",
        null,
        "通信报警=" +
          value(v.communication_alarm) +
          " · 剩余异常 " +
          action.validation.findings.length +
          " 项",
      ),
      el("p", null, "数据库已保存修改前备份、执行结果和验证采样。"),
    );
    box.append(card);
  }
  function renderAudit() {
    const audit = $("plc-audit");
    audit.replaceChildren();
    if (!data.actions.length)
      audit.append(el("p", "empty-copy", "尚无修复记录。"));
    data.actions.forEach((action) => {
      const row = el("div", "plc-audit-entry");
      const status =
        action.status === "auto_rolled_back"
          ? "验证未通过 · 自动恢复"
          : action.rolled_back
            ? "已恢复执行前配置"
            : "修复验证通过";
      row.append(
        el("strong", null, status),
        el(
          "p",
          null,
          formatTime(action.created_at) +
            " · 仿真 v" +
            action.before.revision +
            " → v" +
            action.applied_revision,
        ),
        el(
          "p",
          null,
          "记录 " + action.id.slice(0, 8) + " · 人工确认 · 本机保存",
        ),
      );
      if (!action.rolled_back) {
        const button = el("button", "button button-light", "恢复此仿真备份");
        button.dataset.plcRollback = action.id;
        button.dataset.revision = action.applied_revision;
        button.disabled =
          busy || data.plant.revision !== action.applied_revision;
        button.addEventListener("click", () =>
          operate(async () => {
            await jsonPost("/api/plc/actions/" + action.id + "/rollback", {
              approved: true,
              expected_revision: data.plant.revision,
            });
            return "已恢复执行前仿真备份；可重新诊断核对。";
          }, "恢复备份并回读…"),
        );
        row.append(button);
        if (data.plant.revision !== action.applied_revision)
          row.append(el("p", null, "当前版本已变化，关闭此备份的回滚入口。"));
      }
      audit.append(row);
    });
  }
  $("plc-scenario").addEventListener("change", describeScenario);
  $("plc-approve").addEventListener("change", controls);
  $("plc-inject").addEventListener("click", () => {
    const scenario = $("plc-scenario").value;
    operate(
      async () => {
        await jsonPost("/api/plc/scenario", {
          scenario,
          expected_revision: data.plant.revision,
        });
        return "仿真情景已载入，请运行诊断采集证据。";
      },
      "载入故障情景…",
      "plc-inject",
    );
  });
  $("plc-diagnose").addEventListener("click", () => {
    const selected = $("plc-scenario").value;
    operate(
      async () => {
        let currentRevision = data.plant.revision;
        if (selected !== data.plant.scenario) {
          const loaded = await jsonPost("/api/plc/scenario", {
            scenario: selected,
            expected_revision: currentRevision,
          });
          currentRevision = loaded.plant.revision;
        }
        const previous = report;
        const result = await jsonPost("/api/plc/diagnose", {
          expected_revision: currentRevision,
        });
        const same =
          previous?.revision === result.revision &&
          JSON.stringify(previous.findings) === JSON.stringify(result.findings);
        return (
          "诊断完成 #" +
          result.id.slice(0, 8) +
          "。" +
          result.summary +
          (same
            ? " 当前故障未改变，本次结论与上次相同；修复需单独确认执行。"
            : result.plan
              ? " 查看下方结果与右侧修复方案。"
              : " 请查看下方证据和检查建议。")
        );
      },
      "执行采集、质量检查、关联分析和修复规划…",
      "plc-diagnose",
    );
  });
  $("plc-execute").addEventListener("click", () =>
    operate(
      async () => {
        const action = await jsonPost(
          "/api/plc/runs/" + report.id + "/execute",
          {
            approved: $("plc-approve").checked,
            expected_revision: data.plant.revision,
          },
        );
        return action.status === "verified" && !action.rolled_back
          ? "仿真配置已修复，回读验证通过。"
          : "配置已恢复，请重新诊断并核对验证记录。";
      },
      "校验版本 → 保存备份 → 修改仿真配置 → 回读验证…",
      "plc-execute",
    ),
  );
  $("plc-attach").addEventListener("click", () =>
    operate(async () => {
      const text =
        "[PLC 软件仿真诊断] 记录 " +
        report.id +
        " / v" +
        report.revision +
        "\n" +
        report.summary +
        "\n" +
        report.findings.map((f) => f.title + "：" + f.evidence).join("\n") +
        "\n仅为软件仿真，无实机采样。";
      await jsonPost(
        "/api/orders/" + encodeURIComponent(currentOrder()) + "/observations",
        {
          id: "plc-" + report.id,
          text,
        },
      );
      await refresh();
      return "PLC 仿真诊断摘要已关联当前工单，可在排障工作台和交接包查看。";
    }, "保存至工单…"),
  );
  $("plc-export").addEventListener("click", () => {
    if (!data) return;
    const payload = {
      exported_at: new Date().toISOString(),
      order_id: currentOrder(),
      scope: "PLC 软件仿真；最近 10 次诊断、20 次修复；无实机连接",
      ...data,
    };
    const url = URL.createObjectURL(
      new Blob([JSON.stringify(payload, null, 2)], {
        type: "application/json",
      }),
    );
    const a = el("a");
    a.href = url;
    a.download = "plc-diagnostic-v" + data.plant.revision + ".json";
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
  const expiryTimer = setInterval(() => {
    if (data && !busy) controls();
  }, 1000);
  window.addEventListener("pagehide", () => clearInterval(expiryTimer), {
    once: true,
  });
  return { load };
}
