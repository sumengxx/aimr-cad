(() => {
  const solidworks = $('environmentSolidWorks');
  const connect = $('connectSolidWorks');
  const ai = $('environmentAI');
  const button = $('refreshEnvironment');
  const guide = $('workbenchGuide');
  const guideToggle = $('workbenchGuideToggle');
  let lastSolidWorks;
  let connecting = false;
  let requestId = 0;

  function badge(element, state, label) {
    element.dataset.state = state;
    if (element.textContent !== label) element.textContent = label;
  }

  function syncConnect(native) {
    if (!connect) return;
    const canConnect = Boolean(native && !native.ready && !native.guards_pending &&
      native.sldworks_count !== null && native.sldworks_count <= 1);
    connect.hidden = !canConnect;
    connect.disabled = connecting || !canConnect;
    if (canConnect) {
      connect.textContent = native.sldworks_count === 1 ? '一键绑定 SolidWorks' : '一键启动 SolidWorks';
    }
  }

  function render(data) {
    const {solidworks: native, ai: profile} = data;
    lastSolidWorks = native;
    const isOptionalIdle = !native.ready && native.bound_pid === null && !native.guards_pending &&
      native.sldworks_count !== null && !(native.sldworks_count > 1);
    const nativeLabel = native.ready ? `已就绪 (PID ${native.bound_pid})` : native.guards_pending ? '守卫待复核'
      : isOptionalIdle ? '可选（开源 3D 已就绪）'
      : native.sldworks_count === null ? '检测失败'
      : native.bound_pid === null ? '多个实例'
      : !native.pid_running ? '绑定 PID 已退出' : '多个实例';
    badge(solidworks, native.ready ? 'ready' : 'notice', 'SolidWorks · ' + nativeLabel);
    solidworks.title = native.hint;
    syncConnect(native);
    badge(ai, profile.configured ? 'ready' : 'notice', profile.configured ? 'AI · ' + profile.model : 'AI · 未配置');
    ai.title = profile.configured ? `${profile.provider} / ${profile.model} · 打开 AI 设置` : '打开 AI 设置';
    ai.setAttribute('aria-label', ai.title);
    workflowHint('environmentHint', (native.ready || isOptionalIdle) ? '' : native.hint);
    $('homeReadiness').hidden = native.ready && profile.configured;
    $('homeSolidWorksHint').hidden = native.ready;
    workflowHint('homeSolidWorksHint', native.hint);
    $('homeAIHint').hidden = profile.configured;
    workflowHint('drawingProvider', profile.configured ? `${profile.provider} / ${profile.model}` : '尚未保存 AI 模型');
    document.dispatchEvent(new Event('workbench-environment-change'));
  }

  async function connectSolidWorks() {
    if (!connect || connecting) return;
    connecting = true;
    connect.disabled = true;
    workflowHint('environmentHint', '正在连接 SolidWorks…');
    try {
      const response = await fetch('/api/workbench/solidworks/connect', {
        method: 'POST',
        headers: {'X-AIMR-AI-Settings': '1'},
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        workflowHint('environmentHint', typeof data.detail === 'string' ? data.detail : '无法连接 SolidWorks。');
        return;
      }
      workflowHint('environmentHint', data.hint || '已连接 SolidWorks。');
      await refresh();
      if (data.action === 'launched') {
        setTimeout(refresh, 3000);
        setTimeout(refresh, 10000);
      }
    } catch {
      workflowHint('environmentHint', '连接 SolidWorks 请求失败，请检查本地 Web 服务。');
    } finally {
      connecting = false;
      syncConnect(lastSolidWorks);
    }
  }

  async function refresh() {
    const id = ++requestId;
    button.disabled = true;
    try {
      const response = await fetch('/api/workbench/environment', {
        headers: {'X-AIMR-AI-Settings': '1'}, cache: 'no-store',
      });
      if (!response.ok) throw new Error('environment request failed');
      const data = await response.json();
      if (id === requestId) render(data);
    } catch {
      if (id !== requestId) return;
      badge(solidworks, 'notice', 'SolidWorks · 无法检测');
      badge(ai, 'notice', 'AI · 无法检测');
      workflowHint('environmentHint', '暂时无法读取环境状态，请检查本地 Web 服务后刷新。');
    } finally {
      if (id === requestId) button.disabled = false;
    }
  }

  guideToggle.onclick = () => {
    guide.hidden = !guide.hidden;
    guideToggle.setAttribute('aria-expanded', String(!guide.hidden));
  };
  guide.addEventListener('click', event => {
    if (event.target.closest('button')) {
      guide.hidden = true;
      guideToggle.setAttribute('aria-expanded', 'false');
    }
  });
  button.onclick = refresh;
  if (connect) connect.onclick = connectSolidWorks;
  window.workbenchEnvironment = {
    refresh,
    get nativeBlock() { return lastSolidWorks && !lastSolidWorks.ready ? lastSolidWorks.hint : ''; },
  };
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden && !button.disabled) refresh();
  });
  setInterval(() => {
    if (!document.hidden && !button.disabled) refresh();
  }, 30_000);
  let runtimeSynced = false;
  async function syncRuntimeVersion() {
    if (runtimeSynced) return;
    runtimeSynced = true;
    try {
      const response = await fetch('/api/workbench/runtime', {cache: 'no-store'});
      if (!response.ok) return;
      const data = await response.json();
      const footer = $('sidebarVersionFooter');
      if (footer && data && data.version) {
        footer.textContent = `v${data.version} · GPL-3.0`;
      }
    } catch {
      // Keep the static version fallback when /api/workbench/runtime is unavailable.
    }
  }

  refresh();
  syncRuntimeVersion();
})();
