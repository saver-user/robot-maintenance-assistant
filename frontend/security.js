// Session secrets remain in memory; the browser handles the HttpOnly cookie.
export async function initSecurity() {
  const nativeFetch = window.fetch.bind(window);
  const status = await nativeFetch('/api/security/status').then((r) => r.json());
  if (!status.enabled) return;

  let session = null;
  const response = await nativeFetch('/api/security/me');
  if (response.ok) session = await response.json();

  if (!session) {
    session = await new Promise((resolve) => {
      const overlay = document.createElement('div');
      overlay.className = 'security-overlay';
      const form = document.createElement('form');
      form.className = 'security-login';
      form.innerHTML =
        '<h1>机维 · 企业工作区</h1>' +
        '<p>使用管理员分配的实名账号登录</p>' +
        '<label>账号<input name="username" autocomplete="username" required maxlength="80"></label>' +
        '<label>密码<input name="password" type="password" autocomplete="current-password" required maxlength="256"></label>' +
        '<p role="status"></p>' +
        '<button class="button button-primary">登录工作台</button>';
      overlay.append(form);
      document.body.append(overlay);
      form.addEventListener('submit', async (e) => {
        e.preventDefault();
        const button = form.querySelector('button');
        button.disabled = true;
        try {
          const values = new FormData(form);
          const res = await nativeFetch('/api/security/login', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(Object.fromEntries(values)),
          });
          const data = await res.json();
          if (!res.ok) throw new Error(data.detail || '登录失败');
          form.reset();
          overlay.remove();
          resolve(data);
        } catch (err) {
          form.querySelector('[role=status]').textContent = err.message;
        } finally {
          button.disabled = false;
        }
      });
    });
  }

  function el(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function fmtEpoch(sec) {
    if (!sec) return '-';
    return new Intl.DateTimeFormat('zh-CN', {
      timeZone: 'Asia/Shanghai',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
      hour12: false,
    }).format(new Date(sec * 1000));
  }

  async function secFetch(path, options = {}) {
    const headers = new Headers(options.headers);
    headers.set('X-CSRF-Token', session.csrf);
    const res = await nativeFetch(path, { ...options, headers });
    if (res.status === 401) location.reload();
    return res;
  }

  async function findApprovedCode(pathname, expectedRevision) {
    try {
      const res = await secFetch('/api/security/approval-requests');
      if (!res.ok) return null;
      const data = await res.json();
      const match = (data.requests || []).find(
        (r) =>
          r.can_execute &&
          r.path === pathname &&
          Number(r.expected_revision) === Number(expectedRevision) &&
          r.approval_id,
      );
      return match ? match.approval_id : null;
    } catch {
      return null;
    }
  }

  function openApprovalActionDialog(pathname, expectedRevision) {
    return new Promise((resolve) => {
      const overlay = el('div', 'sec-modal-overlay');
      const card = el('div', 'sec-modal-card sec-modal-narrow');
      const actionType = pathname.endsWith('/rollback') ? 'rollback' : 'execute';
      const activeOrder =
        document.getElementById('active-order-select')?.value || '';
      card.append(
        el('h2', null, '双人修复审批门禁'),
        el(
          'p',
          'small-note',
          `当前操作（${actionType === 'rollback' ? '回滚配置备份' : '执行仿真修复'} · PLC v${expectedRevision || '?'}）尚未获得另一位工程师的审批放行。`,
        ),
      );
      const summaryInput = el('input', 'full-input');
      summaryInput.value =
        (actionType === 'rollback' ? '回滚仿真配置备份' : '执行仿真网关修复') +
        (activeOrder ? `（工单 ${activeOrder}）` : '');
      summaryInput.maxLength = 400;
      const sumLabel = el('label', 'form-label', '变更申请摘要（展示给审批工程师核对）');
      const statusText = el('p', 'small-note');

      const submitReqBtn = el(
        'button',
        'button button-primary full-width',
        '提交至双人审批待办队列 →',
      );
      submitReqBtn.type = 'button';
      submitReqBtn.onclick = async () => {
        submitReqBtn.disabled = true;
        try {
          const res = await secFetch('/api/security/approval-requests', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
              path: pathname,
              expected_revision: Number(expectedRevision),
              order_id: activeOrder,
              action_type: actionType,
              summary: summaryInput.value.trim() || '修复变更审批申请',
            }),
          });
          const data = await res.json();
          if (!res.ok) throw new Error(data.detail || '提交审批失败');
          statusText.textContent = data.already_pending
            ? '已有相同待审批申请，请通知另一位工程师在“审批修复”待办中核对批准。'
            : '已提交审批申请！另一位工程师批准后，再次点击执行即可自动放行。';
          refreshPendingBadge();
        } catch (err) {
          statusText.textContent = err.message;
        } finally {
          submitReqBtn.disabled = false;
        }
      };

      const manualDetails = el('details', 'sec-manual-code');
      manualDetails.append(el('summary', null, '已有另一位工程师签发的审批码？展开输入'));
      const codeInput = el('input', 'full-input');
      codeInput.placeholder = '粘贴 5 分钟内一次有效的审批码';
      const useCodeBtn = el('button', 'button button-light', '使用此审批码立即执行');
      useCodeBtn.type = 'button';
      useCodeBtn.onclick = () => {
        const val = codeInput.value.trim();
        if (!val) {
          statusText.textContent = '请输入有效审批码';
          return;
        }
        overlay.remove();
        resolve(val);
      };
      manualDetails.append(codeInput, useCodeBtn);

      const closeBtn = el('button', 'text-button', '关闭');
      closeBtn.type = 'button';
      closeBtn.onclick = () => {
        overlay.remove();
        resolve(null);
      };

      card.append(sumLabel, summaryInput, submitReqBtn, statusText, manualDetails, closeBtn);
      overlay.append(card);
      document.body.append(overlay);
    });
  }

  window.fetch = async (input, options = {}) => {
    const url = new URL(typeof input === 'string' ? input : input.url, location.href);
    if (url.origin === location.origin && url.pathname.startsWith('/api/')) {
      const headers = new Headers(options.headers);
      headers.set('X-CSRF-Token', session.csrf);
      if (
        /^\/api\/(plc|agent)\/.+\/(execute|rollback)$/.test(url.pathname) &&
        !headers.get('X-Repair-Approval')
      ) {
        let expectedRevision = null;
        try {
          if (typeof options.body === 'string') {
            expectedRevision = JSON.parse(options.body).expected_revision;
          }
        } catch {
          expectedRevision = null;
        }
        let approval = expectedRevision
          ? await findApprovedCode(url.pathname, expectedRevision)
          : null;
        if (!approval) {
          approval = await openApprovalActionDialog(url.pathname, expectedRevision);
        }
        if (!approval) throw new Error('修复需要另一位工程师在审批队列中核对批准');
        headers.set('X-Repair-Approval', approval.trim());
      }
      options = { ...options, headers };
    }
    const res = await nativeFetch(input, options);
    if (res.status === 401) location.reload();
    return res;
  };

  let pendingBadge = null;
  async function refreshPendingBadge() {
    if (!pendingBadge) return;
    try {
      const res = await secFetch('/api/security/approval-requests');
      if (!res.ok) return;
      const data = await res.json();
      const count = data.pending_for_me || 0;
      pendingBadge.hidden = count === 0;
      pendingBadge.textContent = `待审 ${count}`;
    } catch {
      /* ignore transient errors */
    }
  }

  function statusLabel(s) {
    return (
      {
        pending: '待审批',
        approved: '已批准（待执行）',
        executed: '已执行完成',
        rejected: '已驳回',
        expired: '已过期',
        revoked: '已撤销',
      }[s] || s
    );
  }

  async function openGovernanceModal(initialTab = 'approvals') {
    const overlay = el('div', 'sec-modal-overlay');
    const modal = el('div', 'sec-modal-card');
    const head = el('div', 'panel-head');
    head.append(el('h2', null, '企业安全治理 · 双人审批与审计中心'));
    const closeBtn = el('button', 'text-button', '关闭 ✕');
    closeBtn.type = 'button';
    closeBtn.onclick = () => {
      overlay.remove();
      refreshPendingBadge();
    };
    head.append(closeBtn);

    const tabs = el('div', 'sec-tabs');
    const body = el('div', 'sec-modal-body');
    const tabDefs = [
      ['approvals', '双人审批待办'],
      ['audit', '哈希链审计台账'],
    ];
    if (session.role === 'admin') {
      tabDefs.push(['users', '账号权限治理']);
    }

    let currentTab = initialTab;
    function renderTabs() {
      tabs.replaceChildren();
      tabDefs.forEach(([key, label]) => {
        const b = el('button', 'sec-tab' + (currentTab === key ? ' active' : ''), label);
        b.type = 'button';
        b.onclick = () => {
          currentTab = key;
          renderTabs();
          loadTab();
        };
        tabs.append(b);
      });
    }

    async function loadApprovalsTab() {
      body.replaceChildren(el('p', 'small-note', '正在加载审批队列…'));
      const res = await secFetch('/api/security/approval-requests');
      const data = await res.json();
      body.replaceChildren();
      if (!res.ok) {
        body.append(el('p', 'error-text', data.detail || '读取失败'));
        return;
      }
      const list = el('div', 'sec-list');
      const reqs = data.requests || [];
      if (!reqs.length) {
        list.append(
          el(
            'p',
            'small-note',
            '当前没有审批申请。执行工程师在 PLC 或统一智能体页面点击执行修复时，可直接发起审批申请。',
          ),
        );
      }
      reqs.forEach((item) => {
        const card = el('div', 'sec-item');
        const top = el('div', 'sec-item-head');
        top.append(
          el(
            'strong',
            null,
            `${item.summary} · PLC v${item.expected_revision}${item.order_id ? ' · ' + item.order_id : ''}`,
          ),
          el(
            'span',
            'status ' +
              (item.status === 'approved' || item.status === 'executed'
                ? 'good'
                : item.status === 'rejected'
                  ? 'error'
                  : 'pending'),
            statusLabel(item.status),
          ),
        );
        card.append(
          top,
          el(
            'p',
            'small-note',
            `申请人：${item.requester} · 提交于 ${fmtEpoch(item.created_at)}` +
              (item.reviewer ? ` · 审批人：${item.reviewer}` : '') +
              (item.review_note ? ` · 意见：${item.review_note}` : ''),
          ),
          el('code', 'sec-path-code', item.path),
        );
        if (item.can_review) {
          const reviewRow = el('div', 'sec-review-row');
          const noteInput = el('input', 'full-input');
          noteInput.placeholder = '填写核对意见（可选）';
          const okBtn = el('button', 'button button-primary compact-btn', '✓ 同意批准');
          const rejectBtn = el('button', 'button button-light compact-btn', '✕ 驳回');
          okBtn.type = 'button';
          rejectBtn.type = 'button';
          const decide = async (decision) => {
            okBtn.disabled = true;
            rejectBtn.disabled = true;
            const r = await secFetch(
              `/api/security/approval-requests/${encodeURIComponent(item.id)}/decide`,
              {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ decision, review_note: noteInput.value.trim() }),
              },
            );
            const out = await r.json();
            if (!r.ok) alert(out.detail || '审批失败');
            await loadApprovalsTab();
            refreshPendingBadge();
          };
          okBtn.onclick = () => decide('approve');
          rejectBtn.onclick = () => decide('reject');
          reviewRow.append(noteInput, okBtn, rejectBtn);
          card.append(reviewRow);
        } else if (item.can_execute) {
          card.append(
            el(
              'p',
              'small-note',
              '✓ 已获另一位工程师批准！回到 PLC 或统一智能体页面点击执行，系统将自动携带审批放行。',
            ),
          );
        }
        list.append(card);
      });
      body.append(list);

      // Legacy manual code fallback inside collapsible details
      const fallback = el('details', 'sec-manual-code');
      fallback.append(el('summary', null, '应急手动签发审批码（高级 / 兼容模式）'));
      const pathIn = el('input', 'full-input');
      pathIn.placeholder = '/api/plc/runs/<run_id>/execute';
      const revIn = el('input', 'full-input');
      revIn.type = 'number';
      revIn.min = '1';
      revIn.placeholder = 'PLC 版本号（如 1）';
      const issueBtn = el('button', 'button button-light compact-btn', '签发 5 分钟一次性审批码');
      const issueOut = el('p', 'small-note');
      issueBtn.type = 'button';
      issueBtn.onclick = async () => {
        const r = await secFetch('/api/security/approvals', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            path: pathIn.value.trim(),
            expected_revision: Number(revIn.value),
          }),
        });
        const d = await r.json();
        issueOut.textContent = r.ok
          ? `审批码（5 分钟有效）：${d.approval_id}`
          : typeof d.detail === 'string'
            ? d.detail
            : '参数无效';
      };
      fallback.append(pathIn, revIn, issueBtn, issueOut);
      body.append(fallback);
    }

    async function loadAuditTab(actorFilter = '', keyword = '') {
      body.replaceChildren(el('p', 'small-note', '正在校验审计哈希链…'));
      const params = new URLSearchParams();
      if (actorFilter) params.set('actor', actorFilter);
      if (keyword) params.set('q', keyword);
      const res = await secFetch('/api/security/audit?' + params.toString());
      const data = await res.json();
      body.replaceChildren();
      if (!res.ok) {
        body.append(el('p', 'error-text', data.detail || '读取审计失败'));
        return;
      }
      const chainBar = el('div', 'sec-chain-bar');
      chainBar.append(
        el(
          'span',
          'status ' + (data.valid_chain ? 'good' : 'error'),
          data.valid_chain ? '✓ 哈希链校验完整' : '⚠ 检测到审计链篡改',
        ),
        el(
          'small',
          null,
          `共 ${data.total} 条 · 链头 ${String(data.head || '').slice(0, 16)}…`,
        ),
      );
      const filterRow = el('div', 'sec-review-row');
      const actorIn = el('input', 'full-input');
      actorIn.placeholder = '按账号筛选（如 alice）';
      actorIn.value = actorFilter;
      const qIn = el('input', 'full-input');
      qIn.placeholder = '按动作或路径关键字筛选';
      qIn.value = keyword;
      const searchBtn = el('button', 'button button-light compact-btn', '筛选');
      searchBtn.type = 'button';
      searchBtn.onclick = () => loadAuditTab(actorIn.value.trim(), qIn.value.trim());
      filterRow.append(actorIn, qIn, searchBtn);

      const table = el('div', 'sec-list');
      (data.entries || [])
        .slice()
        .reverse()
        .slice(0, 80)
        .forEach((row) => {
          let p = {};
          try {
            p = JSON.parse(row.payload);
          } catch {
            p = { path: row.payload };
          }
          const item = el('div', 'sec-audit-row');
          item.append(
            el('strong', null, `#${row.sequence} · ${p.action || p.method + ' ' + p.path}`),
            el(
              'p',
              'small-note',
              `${fmtEpoch(p.at)} · 操作人：${p.actor || '-'} · ${p.method || ''} ${p.path || ''} · HTTP ${p.status ?? '-'}`,
            ),
          );
          table.append(item);
        });
      body.append(chainBar, filterRow, table);
    }

    async function loadUsersTab() {
      body.replaceChildren(el('p', 'small-note', '正在读取实名账号台账…'));
      const res = await secFetch('/api/security/users');
      const data = await res.json();
      body.replaceChildren();
      if (!res.ok) {
        body.append(el('p', 'error-text', data.detail || '读取账号失败'));
        return;
      }
      const form = el('form', 'inline-form');
      form.innerHTML =
        '<div class="form-grid">' +
        '<label><span>新账号 *</span><input name="username" required pattern="[A-Za-z0-9_.-]{2,80}" placeholder="如 wang_eng"></label>' +
        '<label><span>初始密码（≥12位）*</span><input name="password" type="password" required minlength="12"></label>' +
        '<label><span>角色 *</span><select name="role">' +
        '<option value="viewer">viewer（只读）</option>' +
        '<option value="operator">operator（现场维修员）</option>' +
        '<option value="engineer" selected>engineer（设备工程师）</option>' +
        '<option value="admin">admin（系统管理员）</option>' +
        '</select></label></div>' +
        '<button type="submit" class="button button-primary compact-btn">＋ 创建实名账号</button>' +
        '<p class="small-note" data-user-msg></p>';
      form.addEventListener('submit', async (e) => {
        e.preventDefault();
        const fd = new FormData(form);
        const r = await secFetch('/api/security/users', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(Object.fromEntries(fd)),
        });
        const out = await r.json();
        if (!r.ok) {
          form.querySelector('[data-user-msg]').textContent = out.detail || '创建失败';
          return;
        }
        await loadUsersTab();
      });

      const list = el('div', 'sec-list');
      (data.users || []).forEach((u) => {
        const card = el('div', 'sec-item');
        const headRow = el('div', 'sec-item-head');
        headRow.append(
          el('strong', null, `${u.username}（${u.role}）`),
          el('span', 'status ' + (u.active ? 'good' : 'error'), u.active ? '启用' : '已停用'),
        );
        card.append(
          headRow,
          el('p', 'small-note', `当前活跃会话：${u.active_sessions} 个`),
        );
        if (u.username !== session.username) {
          const row = el('div', 'sec-review-row');
          const roleSel = el('select', 'full-input');
          ['viewer', 'operator', 'engineer', 'admin'].forEach((role) => {
            const opt = el('option', null, role);
            opt.value = role;
            if (role === u.role) opt.selected = true;
            roleSel.append(opt);
          });
          const saveRoleBtn = el('button', 'button button-light compact-btn', '更新角色');
          saveRoleBtn.type = 'button';
          saveRoleBtn.onclick = async () => {
            const r = await secFetch(`/api/security/users/${encodeURIComponent(u.username)}`, {
              method: 'PATCH',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ role: roleSel.value }),
            });
            const out = await r.json();
            if (!r.ok) alert(out.detail || '更新失败');
            await loadUsersTab();
          };
          const toggleBtn = el(
            'button',
            'button button-light compact-btn',
            u.active ? '停用账号' : '重新启用',
          );
          toggleBtn.type = 'button';
          toggleBtn.onclick = async () => {
            const r = await secFetch(`/api/security/users/${encodeURIComponent(u.username)}`, {
              method: 'PATCH',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ active: !u.active }),
            });
            const out = await r.json();
            if (!r.ok) alert(out.detail || '操作失败');
            await loadUsersTab();
          };
          row.append(roleSel, saveRoleBtn, toggleBtn);
          card.append(row);
        }
        list.append(card);
      });
      body.append(form, list);
    }

    function loadTab() {
      if (currentTab === 'approvals') loadApprovalsTab();
      else if (currentTab === 'audit') loadAuditTab();
      else if (currentTab === 'users') loadUsersTab();
    }

    renderTabs();
    modal.append(head, tabs, body);
    overlay.append(modal);
    document.body.append(overlay);
    loadTab();
  }

  const controls = document.createElement('div');
  controls.className = 'security-controls';
  const label = document.createElement('span');
  label.textContent = session.username + ' · ' + session.role;
  const logout = document.createElement('button');
  logout.className = 'text-button';
  logout.textContent = '退出';
  logout.onclick = async () => {
    await fetch('/api/security/logout', { method: 'POST' });
    location.reload();
  };
  controls.append(label, logout);

  if (['engineer', 'admin'].includes(session.role)) {
    const approve = document.createElement('button');
    approve.className = 'text-button';
    approve.textContent = '审批修复';
    approve.onclick = () => openGovernanceModal('approvals');
    pendingBadge = document.createElement('span');
    pendingBadge.className = 'priority-pill p0';
    pendingBadge.hidden = true;
    controls.append(approve, pendingBadge);

    const audit = document.createElement('button');
    audit.className = 'text-button';
    audit.textContent = '审计记录';
    audit.onclick = async () => {
      const res = await fetch('/api/security/audit');
      const data = await res.json();
      if (!res.ok) {
        alert(data.detail || '读取失败');
        return;
      }
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = 'maintenance-audit.json';
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    };
    controls.append(audit);
    refreshPendingBadge();
  }

  document.querySelector('.top-actions').prepend(controls);
  document.querySelector('.environment').textContent = '实名权限 · 仿真设备';
}
