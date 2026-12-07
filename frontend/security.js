// Session secrets remain in memory; the browser handles the HttpOnly cookie.
export async function initSecurity() {
  const nativeFetch = window.fetch.bind(window);
  const status = await nativeFetch('/api/security/status').then(r => r.json());
  if (!status.enabled) return;
  let session = null;
  const response = await nativeFetch('/api/security/me');
  if (response.ok) session = await response.json();
  if (!session) {
    session = await new Promise(resolve => {
      const overlay = document.createElement('div');
      overlay.className = 'security-overlay';
      const form = document.createElement('form');
      form.className = 'security-login';
      form.innerHTML = '<h1>机维 · 企业工作区</h1><p>使用管理员分配的实名账号登录</p><label>账号<input name="username" autocomplete="username" required maxlength="80"></label><label>密码<input name="password" type="password" autocomplete="current-password" required maxlength="256"></label><p role="status"></p><button class="button button-primary">登录工作台</button>';
      overlay.append(form); document.body.append(overlay);
      form.addEventListener('submit', async e => {
        e.preventDefault();
        const button = form.querySelector('button'); button.disabled = true;
        try {
          const values = new FormData(form);
          const res = await nativeFetch('/api/security/login', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(Object.fromEntries(values))});
          const data = await res.json();
          if (!res.ok) throw new Error(data.detail || '登录失败');
          form.reset(); overlay.remove(); resolve(data);
        } catch (err) { form.querySelector('[role=status]').textContent = err.message; }
        finally { button.disabled = false; }
      });
    });
  }
  window.fetch = async (input, options = {}) => {
    const url = new URL(typeof input === 'string' ? input : input.url, location.href);
    if (url.origin === location.origin && url.pathname.startsWith('/api/')) {
      const headers = new Headers(options.headers);
      headers.set('X-CSRF-Token', session.csrf);
      if (/\/(execute|rollback)$/.test(url.pathname)) {
        const approval = prompt('输入另一位工程师审核当前修复和版本后生成的审批码（5 分钟内有效）');
        if (!approval) throw new Error('修复需要另一位工程师审批');
        headers.set('X-Repair-Approval', approval.trim());
      }
      options = {...options, headers};
    }
    const res = await nativeFetch(input, options);
    if (res.status === 401) location.reload();
    return res;
  };
  const controls = document.createElement('div'); controls.className = 'security-controls';
  const label = document.createElement('span'); label.textContent = session.username + ' · ' + session.role;
  const logout = document.createElement('button'); logout.className = 'text-button'; logout.textContent = '退出';
  logout.onclick = async () => { await fetch('/api/security/logout', {method:'POST'}); location.reload(); };
  controls.append(label, logout);
  if (['engineer', 'admin'].includes(session.role)) {
    const approve = document.createElement('button'); approve.className = 'text-button'; approve.textContent = '审批修复';
    approve.onclick = async () => {
      const path = prompt('核对诊断结果后，输入待审批的修复 API 路径（含诊断或操作编号）');
      if (!path) return;
      const revision = Number(prompt('输入已核对的当前 PLC 版本号'));
      if (!Number.isInteger(revision) || revision < 1) return;
      const res = await fetch('/api/security/approvals', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({path,expected_revision:revision})});
      const data = await res.json();
      if (res.ok) prompt('将审批码交给另一位执行工程师；绑定路径和版本，5 分钟内一次有效', data.approval_id);
      else alert(typeof data.detail === 'string' ? data.detail : '审批参数无效');
    }; controls.append(approve);
    const audit = document.createElement("button"); audit.className = "text-button"; audit.textContent = "审计记录";
    audit.onclick = async () => {
      const res = await fetch("/api/security/audit"); const data = await res.json();
      if (!res.ok) { alert(data.detail || "读取失败"); return; }
      const blob = new Blob([JSON.stringify(data, null, 2)], {type:"application/json"});
      const url = URL.createObjectURL(blob); const link = document.createElement("a"); link.href = url; link.download = "maintenance-audit.json"; link.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
    }; controls.append(audit);
  }
  document.querySelector('.top-actions').prepend(controls);
  document.querySelector('.environment').textContent = '实名权限 · 仿真设备';
}
