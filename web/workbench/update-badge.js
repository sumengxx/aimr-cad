/* Non-Intrusive Update Checker & SolidWorks 2020–2025 EN/ZH Compatibility UI (v4.0-M4)
 * Strictly on-demand update checks (zero background network calls on page load),
 * verified GitHub-only links, and full zero-COM SolidWorks compatibility summary.
 * UMD-compatible for both browser workbench and Node UI verification tests.
 */
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) {
    module.exports = api;
  }
  if (root) {
    root.workbenchUpdateBadge = api;
  }
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  function esc(s) {
    return String(s ?? '').replace(/[&<>"']/g, (c) => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
    }[c]));
  }

  function safeExternalReleaseUrl(url) {
    const raw = String(url || '').trim();
    return raw.startsWith('https://github.com/') ? raw : '';
  }

  function renderUpdateStatusHtml(res) {
    if (!res || typeof res !== 'object') {
      return '<p class="note">点击「检查 GitHub 新版本」即可按需查询最新公开版本（绝不自动后台联网或下载执行文件）。</p>';
    }
    const tone = res.update_available
      ? 'warn'
      : res.status === 'up_to_date' || res.status === 'ahead_of_release'
        ? 'ok'
        : 'info';
    const badge = res.update_available
      ? `发现新版 v${esc(res.latest_version)}`
      : res.status === 'disabled_offline'
        ? '离线隐私模式'
        : res.status === 'offline_or_unreachable'
          ? '离线可用'
          : `当前 v${esc(res.current_version)}`;
    const link = safeExternalReleaseUrl(res.release_url);
    const btnHtml = link
      ? `<a class="button${res.update_available ? ' primary' : ''}" href="${esc(link)}" target="_blank" rel="noopener noreferrer" style="text-decoration:none;margin-left:auto">前往 GitHub Releases ↗</a>`
      : '';
    const cacheNote = res.from_cache ? '（本地 6 小时缓存）' : '';
    return `
      <div class="dfm-summary-bar" style="margin-top:8px">
        <span class="dfm-score-badge tone-${tone}">${badge}</span>
        <div>
          <strong>${esc(res.message || '')}</strong>
          <div class="note">仓库：<code>${esc(res.repo || '-')}</code> · 当前版本：<code>v${esc(res.current_version || '-')}</code>${cacheNote}</div>
        </div>
        ${btnHtml}
      </div>
    `;
  }

  function renderSwCompatHtml(info) {
    if (!info || typeof info !== 'object') {
      return '<p class="note">正在探测 SolidWorks 2020–2025 中英文兼容状态（零 COM）…</p>';
    }
    const years = Array.isArray(info.supported_years) ? info.supported_years.join(' / ') : '2020–2025';
    const locales = Array.isArray(info.supported_locales) ? info.supported_locales.join(' · ') : 'zh-CN · en-US';
    const detected = info.detected_year
      ? `已检测到 SolidWorks ${esc(info.detected_year)} (v${esc(info.detected_major)})`
      : '未安装 SolidWorks（纯开源 OpenCASCADE 3D 内核全功能可用）';
    const tone = info.detected_year ? 'ok' : 'info';
    const caps = info.capabilities || {};
    const tpl = info.drawing_templates || {};
    return `
      <div class="dfm-summary-bar" style="margin-top:8px">
        <span class="dfm-score-badge tone-${tone}">${info.detected_year ? `SW ${esc(info.detected_year)}` : '纯开源就绪'}</span>
        <div>
          <strong>${detected}</strong>
          <div class="note">官方兼容矩阵：SolidWorks ${esc(years)} · 语言：${esc(locales)} · 零 COM 探测</div>
        </div>
      </div>
      <div class="dfm-metrics-grid" style="margin-top:8px">
        <div class="dfm-metric"><span>中英文基准面自适应</span><strong>${caps.bilingual_en_zh_planes ? '已启用' : '-'}</strong></div>
        <div class="dfm-metric"><span>原生钣金多版本回退</span><strong>${caps.sheet_metal_legacy_fallback ? '2020–2025 全覆盖' : '-'}</strong></div>
        <div class="dfm-metric"><span>A3 图纸模板</span><strong>${tpl.A3 ? '已就绪' : '用内置零 COM PDF'}</strong></div>
        <div class="dfm-metric"><span>无 SW 开源 3D 兜底</span><strong>${caps.opencascade_zero_com_fallback ? 'OpenCASCADE 就绪' : '-'}</strong></div>
      </div>
    `;
  }

  function mountUpdateBadge(deps = {}) {
    const doc = deps.document || (typeof document !== 'undefined' ? document : null);
    const fetchFn = deps.fetch || (typeof fetch === 'function' ? fetch.bind(globalThis) : null);
    if (!doc || !fetchFn) return null;
    const $ = (id) => doc.getElementById(id);

    async function loadSwCompat() {
      const box = $('sysCompatSwBox');
      try {
        const resp = await fetchFn('/api/workbench/sw-compat');
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
        if (box) box.innerHTML = renderSwCompatHtml(data);
        return data;
      } catch (err) {
        if (box) box.innerHTML = `<p class="note">兼容信息读取失败：${esc(err.message || err)}</p>`;
        return null;
      }
    }

    async function checkUpdates(force = false) {
      const box = $('sysCompatUpdateBox');
      const statusEl = $('sysCompatStatus');
      if (statusEl) statusEl.textContent = '正在按需检查 GitHub Releases 最新公开版本（零遥测）…';
      try {
        const url = `/api/workbench/updates/check${force ? '?force=1' : ''}`;
        const resp = await fetchFn(url);
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
        if (box) box.innerHTML = renderUpdateStatusHtml(data);
        if (statusEl) statusEl.textContent = data.message || '版本检查完成。';
        return data;
      } catch (err) {
        if (statusEl) statusEl.textContent = `更新检查失败：${err.message || err}`;
        return null;
      }
    }

    function openDialog() {
      const dlg = $('systemCompatDialog');
      if (dlg) {
        if (typeof dlg.showModal === 'function' && !dlg.open) dlg.showModal();
        else dlg.hidden = false;
      }
      loadSwCompat();
    }

    function closeDialog() {
      const dlg = $('systemCompatDialog');
      if (!dlg) return;
      if (typeof dlg.close === 'function' && dlg.open) dlg.close();
      else dlg.hidden = true;
    }

    $('openSystemCompatBtn')?.addEventListener('click', () => openDialog());
    $('closeSystemCompatBtn')?.addEventListener('click', () => closeDialog());
    $('checkUpdatesBtn')?.addEventListener('click', () => checkUpdates(true));

    return {
      openDialog,
      closeDialog,
      loadSwCompat,
      checkUpdates,
    };
  }

  return {
    safeExternalReleaseUrl,
    renderUpdateStatusHtml,
    renderSwCompatHtml,
    mountUpdateBadge,
  };
});
