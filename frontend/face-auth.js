import { CameraController } from "./camera.js";

/** Face-recognition write-permission gate UI & automatic 403 interception. */
export async function initFaceAuth() {
  const baseFetch = window.fetch.bind(window);
  let faceState = {
    enforced: false,
    env_locked: false,
    profiles_count: 0,
    unlocked: false,
    write_allowed: true,
    session_ttl_minutes: 30,
    vlm_ready: false,
    operator: null,
    recent_logs: [],
  };
  let faceToken = "";
  let countdownTimer = null;
  let activePromptPromise = null;

  function el(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function fmtTime(iso) {
    if (!iso) return "-";
    try {
      return new Intl.DateTimeFormat("zh-CN", {
        timeZone: "Asia/Shanghai",
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
        second: "2-digit",
        hour12: false,
      }).format(new Date(iso));
    } catch {
      return iso;
    }
  }

  function fmtRemain(seconds) {
    const s = Math.max(0, Math.floor(seconds || 0));
    const m = Math.floor(s / 60);
    const r = s % 60;
    return m > 0 ? `${m}分${String(r).padStart(2, "0")}秒` : `${r}秒`;
  }

  async function faceFetch(path, options = {}) {
    const headers = new Headers(options.headers);
    if (faceToken && !headers.has("X-Face-Token")) {
      headers.set("X-Face-Token", faceToken);
    }
    return baseFetch(path, { ...options, headers });
  }

  async function refreshFaceStatus() {
    try {
      const res = await faceFetch("/api/face-auth/status");
      if (!res.ok) return faceState;
      faceState = await res.json();
      renderTopbarWidget();
      return faceState;
    } catch {
      return faceState;
    }
  }

  const ICON_SHIELD =
    '<svg class="ui-ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
    '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/><circle cx="12" cy="10" r="2.5"/><path d="M8.5 16c.7-1.6 2-2.5 3.5-2.5s2.8.9 3.5 2.5"/></svg>';
  const ICON_LOCK =
    '<svg class="ui-ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
    '<rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/></svg>';
  const ICON_UNLOCK =
    '<svg class="ui-ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
    '<rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 7.4-2"/></svg>';

  function setPillContent(btn, iconSvg, text) {
    btn.innerHTML = iconSvg;
    btn.append(document.createTextNode(text));
  }

  // Topbar status widget
  const widget = el("div", "face-gate-widget");
  const gateBtn = el("button", "face-gate-pill");
  setPillContent(gateBtn, ICON_SHIELD, "人脸权限门禁");
  gateBtn.type = "button";
  gateBtn.id = "face-gate-open";
  const quickLockBtn = el("button", "text-button face-quick-lock", "立即锁定");
  quickLockBtn.type = "button";
  quickLockBtn.id = "face-gate-quick-lock";
  quickLockBtn.hidden = true;
  widget.append(gateBtn, quickLockBtn);

  function renderTopbarWidget() {
    if (!faceState.enforced) {
      gateBtn.className = "face-gate-pill off";
      setPillContent(
        gateBtn,
        ICON_SHIELD,
        faceState.profiles_count > 0
          ? `人脸门禁未开启 (${faceState.profiles_count}人)`
          : "人脸权限门禁",
      );
      gateBtn.title = "点击录入授权人脸并开启更改操作人脸权限保护";
      quickLockBtn.hidden = true;
      return;
    }
    if (faceState.unlocked && faceState.operator) {
      const remain = faceState.operator.remaining_seconds ?? 0;
      gateBtn.className = "face-gate-pill unlocked";
      setPillContent(
        gateBtn,
        ICON_UNLOCK,
        `已刷脸：${faceState.operator.name} (${fmtRemain(remain)})`,
      );
      gateBtn.title = "当前已通过人脸识别授权，可执行更改操作；点击管理人脸库或锁定";
      quickLockBtn.hidden = false;
    } else {
      gateBtn.className = "face-gate-pill locked";
      setPillContent(gateBtn, ICON_LOCK, "更改已锁定 · 刷脸解锁");
      gateBtn.title = "当前为只读保护状态，所有更改操作须先通过人脸识别";
      quickLockBtn.hidden = true;
    }
  }

  quickLockBtn.addEventListener("click", async () => {
    quickLockBtn.disabled = true;
    try {
      await faceFetch("/api/face-auth/lock", { method: "POST" });
      faceToken = "";
      await refreshFaceStatus();
    } finally {
      quickLockBtn.disabled = false;
    }
  });

  gateBtn.addEventListener("click", () => {
    const defaultTab =
      faceState.profiles_count === 0
        ? "profiles"
        : faceState.enforced && !faceState.unlocked
          ? "verify"
          : "verify";
    openFaceCenterModal({ initialTab: defaultTab });
  });

  const topActions = document.querySelector(".top-actions");
  if (topActions) {
    topActions.prepend(widget);
  }

  function startCountdownLoop() {
    if (countdownTimer) clearInterval(countdownTimer);
    countdownTimer = setInterval(() => {
      if (faceState.enforced && faceState.unlocked && faceState.operator) {
        faceState.operator.remaining_seconds = Math.max(
          0,
          (faceState.operator.remaining_seconds || 0) - 1,
        );
        if (faceState.operator.remaining_seconds === 0) {
          faceToken = "";
          refreshFaceStatus();
        } else {
          renderTopbarWidget();
        }
      }
    }, 1000);
  }

  function createCameraCaptureWidget({ onCaptured, buttonLabel = "拍摄当前画面" }) {
    const box = el("div", "face-cam-box");
    const viewport = el("div", "face-cam-viewport");
    const video = el("video");
    video.autoplay = true;
    video.muted = true;
    video.playsInline = true;
    const guide = el("div", "face-cam-guide");
    guide.append(el("span", null, "请将人脸置于框内并正对镜头"));
    const overlay = el("div", "detection-overlay");
    viewport.append(video, guide, overlay);

    const statusLine = el("p", "small-note", "点击“开启摄像头”进行实时刷脸，也可直接上传清晰人脸照片。");
    const actions = el("div", "face-cam-actions");
    const openBtn = el("button", "button button-light compact-btn", "◉ 开启摄像头");
    openBtn.type = "button";
    const snapBtn = el("button", "button button-primary compact-btn", buttonLabel);
    snapBtn.type = "button";
    snapBtn.disabled = true;
    const fileLabel = el("label", "button button-light compact-btn upload-button");
    fileLabel.append(document.createTextNode("＋ 上传人脸照"));
    const fileInput = el("input");
    fileInput.type = "file";
    fileInput.accept = "image/png,image/jpeg,image/webp";
    fileLabel.append(fileInput);

    let camOpen = false;
    const controller = new CameraController(video, {
      onStatus: ({ phase, message }) => {
        statusLine.textContent = message;
        snapBtn.disabled = phase !== "ready";
        openBtn.textContent = phase === "ready" ? "关闭摄像头" : "◉ 开启摄像头";
        camOpen = phase === "ready" || phase === "requesting";
      },
    });

    openBtn.onclick = async () => {
      if (camOpen) {
        controller.stop();
        camOpen = false;
      } else {
        await controller.connect();
      }
    };

    snapBtn.onclick = async () => {
      snapBtn.disabled = true;
      try {
        const shot = await controller.capture();
        await onCaptured(shot.file, overlay);
      } catch (err) {
        statusLine.textContent = err.message || "拍摄失败，请重试";
      } finally {
        snapBtn.disabled = controller.phase !== "ready";
      }
    };

    fileInput.addEventListener("change", async (e) => {
      const f = e.target.files?.[0];
      e.target.value = "";
      if (!f) return;
      await onCaptured(f, overlay);
    });

    actions.append(openBtn, snapBtn, fileLabel);
    box.append(viewport, actions, statusLine);

    return {
      node: box,
      stop: () => controller.stop(),
      startCamera: () => controller.connect(),
      setStatus: (txt) => {
        statusLine.textContent = txt;
      },
      renderBox: (bbox, ok, labelText) => {
        overlay.replaceChildren();
        if (!bbox || bbox.length !== 4) return;
        const [x1, y1, x2, y2] = bbox;
        const mark = el("div", "detection-box " + (ok ? "face-box-ok" : "sev-urgent"));
        mark.style.left = x1 * 100 + "%";
        mark.style.top = y1 * 100 + "%";
        mark.style.width = (x2 - x1) * 100 + "%";
        mark.style.height = (y2 - y1) * 100 + "%";
        mark.append(el("span", null, labelText));
        overlay.append(mark);
      },
    };
  }

  function openFaceCenterModal({
    initialTab = "verify",
    interceptReason = "",
    autoCamera = false,
  } = {}) {
    return new Promise((resolve) => {
      const overlay = el("div", "sec-modal-overlay face-modal-overlay");
      const modal = el("div", "sec-modal-card face-modal-card");
      const head = el("div", "panel-head");
      head.append(el("h2", null, "人脸识别权限管理中心 · 更改操作门禁"));
      const closeBtn = el("button", "text-button", "关闭 ✕");
      closeBtn.type = "button";

      let activeCam = null;
      let resolved = false;
      function closeModal(unlockedResult = false) {
        if (resolved) return;
        resolved = true;
        activeCam?.stop();
        activeCam = null;
        overlay.remove();
        refreshFaceStatus();
        resolve(unlockedResult);
      }
      closeBtn.onclick = () => closeModal(false);
      head.append(closeBtn);

      const banner = el("div", "ai-warning face-intercept-banner");
      if (interceptReason) {
        banner.textContent = `操作已拦截：${interceptReason}`;
      } else {
        banner.hidden = true;
      }

      const tabs = el("div", "sec-tabs");
      const body = el("div", "sec-modal-body");
      const tabDefs = [
        ["verify", "刷脸解锁"],
        ["profiles", "授权人脸库"],
        ["policy", "门禁策略与日志"],
      ];
      let currentTab = initialTab;

      function renderTabs() {
        tabs.replaceChildren();
        tabDefs.forEach(([key, label]) => {
          const b = el("button", "sec-tab" + (currentTab === key ? " active" : ""), label);
          b.type = "button";
          b.onclick = () => {
            activeCam?.stop();
            activeCam = null;
            currentTab = key;
            renderTabs();
            loadTab();
          };
          tabs.append(b);
        });
      }

      async function loadVerifyTab() {
        await refreshFaceStatus();
        body.replaceChildren();

        const statusCard = el("div", "face-status-card");
        if (faceState.unlocked && faceState.operator) {
          statusCard.classList.add("unlocked");
          statusCard.append(
            el(
              "strong",
              null,
              `已刷脸授权：${faceState.operator.name}（${faceState.operator.role}）`,
            ),
            el(
              "p",
              "small-note",
              `剩余有效时间 ${fmtRemain(faceState.operator.remaining_seconds)} · ` +
                `人脸相似度 ${Math.round((faceState.operator.similarity || 0) * 100)}%` +
                (faceState.operator.person_score
                  ? ` · OpenCV 预检置信度 ${Math.round(faceState.operator.person_score * 100)}%`
                  : ""),
            ),
          );
          const lockNowBtn = el("button", "button button-light compact-btn", "立即锁定更改权限");
          lockNowBtn.type = "button";
          lockNowBtn.onclick = async () => {
            await faceFetch("/api/face-auth/lock", { method: "POST" });
            faceToken = "";
            await loadVerifyTab();
          };
          statusCard.append(lockNowBtn);
        } else if (faceState.profiles_count === 0) {
          statusCard.append(
            el("strong", null, "尚未录入授权人员人脸档案"),
            el(
              "p",
              "small-note",
              "请先切换到「授权人脸库」录入第一位授权维修员/工程师人脸，系统将自动启用更改操作人脸门禁。",
            ),
          );
          const goEnroll = el("button", "button button-primary compact-btn", "前往录入人脸 →");
          goEnroll.type = "button";
          goEnroll.onclick = () => {
            currentTab = "profiles";
            renderTabs();
            loadTab();
          };
          statusCard.append(goEnroll);
        } else {
          statusCard.classList.add("locked");
          statusCard.append(
            el(
              "strong",
              null,
              faceState.enforced
                ? "更改操作已锁定（只读保护中）"
                : "已录入授权人脸（门禁当前未开启）",
            ),
            el(
              "p",
              "small-note",
              "点击下方摄像头刷脸或上传正面清晰人脸照片，系统将先运行 OpenCV 本地人脸预检，再执行多模态人脸身份核验。",
            ),
          );
        }
        body.append(statusCard);

        if (faceState.profiles_count > 0) {
          const resultBox = el("div", "face-verify-result");
          const cam = createCameraCaptureWidget({
            buttonLabel: "✓ 立即刷脸验证解锁",
            onCaptured: async (file) => {
              resultBox.replaceChildren(
                el("p", "small-note", "正在执行 OpenCV 人脸预检与身份特征比对，请稍候…"),
              );
              const form = new FormData();
              form.append("file", file);
              const res = await faceFetch("/api/face-auth/verify", {
                method: "POST",
                body: form,
              });
              const data = await res.json();
              const personNote = data.person_check?.available
                ? data.person_check.person_detected
                  ? `OpenCV 人脸预检通过 (${Math.round((data.person_check.person_score || 0) * 100)}%)`
                  : "OpenCV 未检出清晰人脸区"
                : "OpenCV 预检跳过";

              if (res.ok && data.verified) {
                faceToken = data.token || "";
                cam.renderBox(
                  data.face_bbox || data.person_check?.person_bbox,
                  true,
                  `已认证 · ${data.operator.name} ${Math.round((data.similarity || 0) * 100)}%`,
                );
                resultBox.replaceChildren(
                  el(
                    "p",
                    "ai-meta-box",
                    `✓ 人脸识别通过！欢迎 ${data.operator.name}（${data.operator.role}）· ` +
                      `${personNote} · 人脸相似度 ${Math.round((data.similarity || 0) * 100)}%`,
                  ),
                );
                await refreshFaceStatus();
                if (interceptReason) {
                  setTimeout(() => closeModal(true), 650);
                } else {
                  await loadVerifyTab();
                }
              } else {
                cam.renderBox(
                  data.face_bbox || data.person_check?.person_bbox,
                  false,
                  "核验未通过",
                );
                resultBox.replaceChildren(
                  el(
                    "p",
                    "ai-warning fault-urgent-banner",
                    `✕ 核验未通过：${data.reason || data.detail || "人脸不匹配"}（${personNote}）`,
                  ),
                );
              }
            },
          });
          activeCam = cam;
          body.append(cam.node, resultBox);
          if (autoCamera) {
            cam.startCamera().catch(() => {});
          }
        }
      }

      async function loadProfilesTab() {
        await refreshFaceStatus();
        body.replaceChildren(el("p", "small-note", "正在加载授权人脸库…"));
        const res = await faceFetch("/api/face-auth/profiles");
        const data = await res.json();
        body.replaceChildren();

        const enrollBox = el("div", "face-enroll-box");
        enrollBox.append(
          el("strong", null, "录入新授权人员人脸"),
          el(
            "p",
            "small-note",
            "录入首位授权人员时将自动开启“更改操作人脸门禁”并解锁当前会话；门禁开启后新增/删除授权人员须先刷脸解锁。",
          ),
        );

        const fields = el("div", "form-grid");
        const nameIn = el("input");
        nameIn.placeholder = "如：李工 / 张伟";
        nameIn.maxLength = 60;
        const roleSel = el("select");
        ["设备工程师", "现场维修员", "安全主管", "系统管理员"].forEach((r) =>
          roleSel.append(new Option(r, r)),
        );
        const deptIn = el("input");
        deptIn.placeholder = "如：装配一线维修班（可选）";
        deptIn.maxLength = 80;

        const wrapLabel = (txt, ctrl) => {
          const l = el("label");
          l.append(el("span", null, txt), ctrl);
          return l;
        };
        fields.append(
          wrapLabel("姓名 *", nameIn),
          wrapLabel("岗位角色", roleSel),
          wrapLabel("班组 / 部门", deptIn),
        );

        const enrollMsg = el("p", "small-note");
        const cam = createCameraCaptureWidget({
          buttonLabel: "＋ 拍摄并录入授权人脸",
          onCaptured: async (file) => {
            const cleanName = nameIn.value.trim();
            if (!cleanName) {
              enrollMsg.textContent = "请先填写授权人员姓名后再拍摄或上传人脸照";
              enrollMsg.className = "small-note error-text";
              nameIn.focus();
              return;
            }
            enrollMsg.className = "small-note";
            enrollMsg.textContent = "正在进行 OpenCV 本地人脸预检与清晰度质检…";
            const form = new FormData();
            form.append("file", file);
            form.append("name", cleanName);
            form.append("role", roleSel.value);
            form.append("department", deptIn.value.trim());
            form.append("enable_gate", "true");
            const r = await faceFetch("/api/face-auth/profiles", {
              method: "POST",
              body: form,
            });
            const out = await r.json();
            if (!r.ok) {
              enrollMsg.className = "small-note error-text";
              enrollMsg.textContent = out.detail || "人脸录入未通过，请正对摄像头重试";
              return;
            }
            if (out.token) faceToken = out.token;
            cam.stop();
            await refreshFaceStatus();
            await loadProfilesTab();
          },
        });
        activeCam = cam;
        enrollBox.append(fields, cam.node, enrollMsg);
        body.append(enrollBox);

        const listTitle = el("h3", "face-subhead", `已录入授权人员（${(data.profiles || []).length} 人）`);
        const grid = el("div", "face-profiles-grid");
        const profiles = data.profiles || [];
        if (!profiles.length) {
          grid.append(el("p", "small-note", "暂无已录入的授权人脸档案。"));
        }
        profiles.forEach((p) => {
          const card = el("div", "face-profile-card");
          const img = el("img");
          img.src = p.photo_url;
          img.alt = p.name;
          const info = el("div", "face-profile-info");
          info.append(
            el("strong", null, p.name),
            el("p", "small-note", `${p.role}${p.department ? " · " + p.department : ""}`),
            el("small", "small-note", `录入于 ${fmtTime(p.created_at)}`),
          );
          const delBtn = el("button", "text-button", "移除授权");
          delBtn.type = "button";
          delBtn.onclick = async () => {
            delBtn.disabled = true;
            try {
              const r = await faceFetch(`/api/face-auth/profiles/${encodeURIComponent(p.id)}`, {
                method: "DELETE",
              });
              const out = await r.json();
              if (!r.ok) {
                enrollMsg.className = "small-note error-text";
                enrollMsg.textContent = out.detail || "移除失败（请先刷脸解锁）";
                return;
              }
              await refreshFaceStatus();
              await loadProfilesTab();
            } finally {
              delBtn.disabled = false;
            }
          };
          card.append(img, info, delBtn);
          grid.append(card);
        });
        body.append(listTitle, grid);
      }

      async function loadPolicyTab() {
        await refreshFaceStatus();
        body.replaceChildren();

        const policyCard = el("div", "face-enroll-box");
        policyCard.append(el("strong", null, "更改操作人脸权限门禁策略"));
        const toggleLabel = el("label", "check-label");
        const toggleInput = el("input");
        toggleInput.type = "checkbox";
        toggleInput.checked = Boolean(faceState.enforced);
        toggleInput.disabled = Boolean(faceState.env_locked);
        toggleLabel.append(
          toggleInput,
          el(
            "span",
            null,
            "强制开启写操作人脸门禁（未通过人脸识别时，所有新增/修改/删除/修复操作一律拦截）",
          ),
        );

        const ttlRow = el("div", "sec-review-row");
        const ttlLabel = el("span", "small-note", "单次刷脸授权有效时长：");
        const ttlSel = el("select");
        [5, 15, 30, 60, 120].forEach((m) =>
          ttlSel.append(new Option(`${m} 分钟`, String(m))),
        );
        ttlSel.value = String(faceState.session_ttl_minutes || 30);
        const saveBtn = el("button", "button button-primary compact-btn", "保存策略");
        saveBtn.type = "button";
        const msg = el("p", "small-note");

        saveBtn.onclick = async () => {
          saveBtn.disabled = true;
          try {
            const r = await faceFetch("/api/face-auth/config", {
              method: "PATCH",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({
                enforce_writes: toggleInput.checked,
                session_ttl_minutes: Number(ttlSel.value),
              }),
            });
            const out = await r.json();
            if (!r.ok) {
              msg.className = "small-note error-text";
              msg.textContent = out.detail || "策略保存失败（请先刷脸解锁）";
              toggleInput.checked = Boolean(faceState.enforced);
              return;
            }
            msg.className = "small-note";
            msg.textContent = `策略已更新：写操作人脸门禁${out.enforced ? "已开启" : "已关闭"}，单次授权 ${out.session_ttl_minutes} 分钟。`;
            await refreshFaceStatus();
          } finally {
            saveBtn.disabled = false;
          }
        };

        ttlRow.append(ttlLabel, ttlSel, saveBtn);
        policyCard.append(toggleLabel, ttlRow, msg);
        body.append(policyCard);

        body.append(el("h3", "face-subhead", "最近人脸权限核验与拦截审计"));
        const logList = el("div", "sec-list");
        const logs = faceState.recent_logs || [];
        if (!logs.length) {
          logList.append(el("p", "small-note", "暂无人脸权限审计记录。"));
        }
        logs.forEach((log) => {
          const item = el("div", "sec-audit-row");
          const top = el("div", "sec-item-head");
          top.append(
            el("strong", null, `${log.action}${log.profile_name ? " · " + log.profile_name : ""}`),
            el(
              "span",
              "status " + (log.matched ? "good" : "error"),
              log.matched ? "通过" : "拦截/拒绝",
            ),
          );
          item.append(
            top,
            el(
              "p",
              "small-note",
              `${fmtTime(log.created_at)} · ${log.reason || "-"}` +
                (log.similarity > 0 ? ` · 相似度 ${Math.round(log.similarity * 100)}%` : ""),
            ),
          );
          logList.append(item);
        });
        body.append(logList);
      }

      function loadTab() {
        if (currentTab === "verify") loadVerifyTab();
        else if (currentTab === "profiles") loadProfilesTab();
        else loadPolicyTab();
      }

      renderTabs();
      modal.append(head, banner, tabs, body);
      overlay.append(modal);
      document.body.append(overlay);
      loadTab();
    });
  }

  function promptFaceUnlock(reason) {
    if (!activePromptPromise) {
      activePromptPromise = openFaceCenterModal({
        initialTab: faceState.profiles_count === 0 ? "profiles" : "verify",
        interceptReason: reason,
        autoCamera: faceState.profiles_count > 0,
      }).finally(() => {
        activePromptPromise = null;
      });
    }
    return activePromptPromise;
  }

  // Wrap global window.fetch to attach X-Face-Token & prompt face unlock on 403 FACE_AUTH_REQUIRED.
  window.fetch = async (input, options = {}) => {
    const url = new URL(typeof input === "string" ? input : input.url, location.href);
    const sameOriginApi = url.origin === location.origin && url.pathname.startsWith("/api/");
    const isFaceEndpoint = url.pathname.startsWith("/api/face-auth/");
    const method = (options.method || "GET").toUpperCase();

    const makeOptions = () => {
      if (!sameOriginApi || !faceToken) return options;
      const headers = new Headers(options.headers);
      if (!headers.has("X-Face-Token")) headers.set("X-Face-Token", faceToken);
      return { ...options, headers };
    };

    const res = await baseFetch(input, makeOptions());
    if (
      sameOriginApi &&
      !isFaceEndpoint &&
      method !== "GET" &&
      res.status === 403
    ) {
      let bodyData = null;
      try {
        bodyData = await res.clone().json();
      } catch {
        bodyData = null;
      }
      if (bodyData && bodyData.code === "FACE_AUTH_REQUIRED") {
        await refreshFaceStatus();
        const unlocked = await promptFaceUnlock(
          bodyData.detail || "请先通过人脸识别后再执行更改操作",
        );
        if (unlocked) {
          return baseFetch(input, makeOptions());
        }
      }
    }
    return res;
  };

  await refreshFaceStatus();
  startCountdownLoop();
}
