/* Local SQLite Project Workspace, Visual Artifact Pickers & Sanitized Diagnostic Exporter (v4.0-M2)
 * Eliminates manual path typing across 3D Viewer, DFM Audit, GB A3 Drawings & 6-Folder Release Packager.
 * UMD-compatible for both browser workbench and Node UI verification tests.
 */
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) {
    module.exports = api;
  }
  if (root) {
    root.workbenchProjectWorkspace = api;
  }
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  function esc(s) {
    return String(s ?? '').replace(/[&<>"']/g, (c) => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
    }[c]));
  }

  const PROCESS_LABELS = {
    cnc_machining: 'CNC 机加工',
    sheet_metal: '钣金下料折弯',
    turning: '车磨回转体',
    injection_molding: '注塑模具',
    '3d_printing': '3D 打印增材',
    assembly: '整机装配',
  };

  function formatBytes(n) {
    const v = Number(n || 0);
    if (v >= 1024 * 1024) return `${(v / (1024 * 1024)).toFixed(2)} MB`;
    if (v >= 1024) return `${(v / 1024).toFixed(1)} KB`;
    return `${v} B`;
  }

  function renderStorageSummaryHtml(info) {
    if (!info || typeof info !== 'object') {
      return '<span class="note">正在读取本地存储布局…</span>';
    }
    const modeLabel = info.mode === 'env_override'
      ? '自定义目录 (AIMR_DATA_DIR)'
      : info.mode === 'user_appdata'
        ? '系统用户目录 (%LOCALAPPDATA%)'
        : '便携工作区模式';
    const tone = info.is_separated ? 'info' : 'ok';
    const db = info.db_stats || {};
    const freeTxt = info.disk_free_gb !== null && info.disk_free_gb !== undefined
      ? `${info.disk_free_gb} GB 可用`
      : '未知';
    return `
      <div class="dfm-summary-bar" style="margin-top:6px">
        <span class="dfm-score-badge tone-${tone}">${esc(modeLabel)}</span>
        <div>
          <strong>数据根目录：<code>${esc(info.data_root || '-')}</code></strong>
          <div class="note">
            SQLite 项目数：<strong>${esc(db.project_count ?? 0)}</strong> ·
            已索引交付件：<strong>${esc(db.artifact_total ?? 0)}</strong> ·
            磁盘余量：<strong>${esc(freeTxt)}</strong>
          </div>
        </div>
      </div>
    `;
  }

  function renderProjectListHtml(projects, activeProjectId) {
    const list = Array.isArray(projects) ? projects : [];
    if (!list.length) {
      return '<p class="note" style="margin:6px 0">暂无本地项目档案。填写上方名称即可新建项目，或点击「扫描同步产物」自动索引已有模型与工程图。</p>';
    }
    const rows = list.map((p) => {
      const procLabel = PROCESS_LABELS[p.process_type] || p.process_type || 'CNC 机加工';
      const tagsHtml = (Array.isArray(p.tags) ? p.tags : [])
        .map((t) => `<span class="case-pill tone-info" style="margin-right:3px">${esc(t)}</span>`)
        .join('');
      const isSelected = activeProjectId && activeProjectId === p.project_id;
      return `
        <tr data-project-row="${esc(p.project_id)}"${isSelected ? ' style="background:rgba(15,106,82,0.08)"' : ''}>
          <td>
            <strong>${esc(p.name)}</strong>
            ${p.description ? `<div class="note">${esc(p.description)}</div>` : ''}
          </td>
          <td><span class="case-pill tone-ok">${esc(procLabel)}</span></td>
          <td>${tagsHtml || '<span class="note">-</span>'}</td>
          <td><strong>${esc(p.artifact_count ?? 0)}</strong> 个</td>
          <td style="white-space:nowrap">
            <button type="button" class="text-link" data-proj-filter="${esc(p.project_id)}">${isSelected ? '查看全部' : '筛选项'}</button>
            <button type="button" class="text-link" data-proj-delete="${esc(p.project_id)}" style="color:#b91c1c;margin-left:6px">删除档案</button>
          </td>
        </tr>
      `;
    }).join('');
    return `
      <div class="case-table-wrap" style="margin-top:8px">
        <table class="case-table">
          <thead>
            <tr><th>项目名称 / 说明</th><th>主工艺</th><th>标签</th><th>关联产物</th><th>操作</th></tr>
          </thead>
          <tbody>${rows}</tbody>
        </table>
      </div>
    `;
  }

  function renderDiagnosticResultHtml(res) {
    if (!res || typeof res !== 'object') {
      return '';
    }
    const dl = res.download_url
      ? `<a class="button primary" href="${esc(res.download_url)}" style="text-decoration:none;margin-left:auto">⬇ 下载脱敏诊断包 (${esc(formatBytes(res.zip_bytes))})</a>`
      : '';
    return `
      <div class="dfm-summary-bar" style="margin-top:8px">
        <span class="dfm-score-badge tone-ok">已脱敏 ${esc(res.redactions_applied ?? 0)} 处</span>
        <div>
          <strong>诊断包 ${esc(res.diagnostic_id)} 已生成（零密钥 / 零客户 CAD 文件）</strong>
          <div class="note">含日志 ${esc(res.included_log_files ?? 0)} 份 · SHA-256: <code>${esc(String(res.zip_sha256 || '').slice(0, 16))}…</code></div>
        </div>
        ${dl}
      </div>
    `;
  }

  function buildSelectOptionsHtml(artifacts, placeholder) {
    const items = Array.isArray(artifacts) ? artifacts : [];
    const ph = placeholder || (items.length ? `-- 从本地库选择（共 ${items.length} 项）--` : '-- 暂无已索引产物（可先建模或点击扫描）--');
    const opts = [`<option value="">${esc(ph)}</option>`];
    for (const item of items) {
      opts.push(`<option value="${esc(item.rel_path)}">${esc(item.label || item.rel_path)}</option>`);
    }
    return opts.join('');
  }

  function populatePickerSelect(selectEl, artifacts, placeholder) {
    if (!selectEl) return 0;
    const prev = String(selectEl.value || '');
    const items = Array.isArray(artifacts) ? artifacts : [];
    selectEl.innerHTML = buildSelectOptionsHtml(items, placeholder);
    if (prev && items.some((it) => it.rel_path === prev)) {
      selectEl.value = prev;
    }
    return items.length;
  }

  const versionLabels = {
    DRAFT: '参数草稿', FAIL: '验收失败', PASS: '几何通过', REVIEW_REQUIRED: '待复核',
    NOT_VERIFIED: '未核验', DAMAGED: '校验失败',
  };

  function renderVersionDeliveryHtml(manifest) {
    if (!manifest || typeof manifest !== 'object') return '';
    const status = String(manifest.readiness_status || 'REVIEW_REQUIRED');
    const tone = status === 'READY_FOR_MANUFACTURING' ? 'ok' : (status === 'READY_WITH_ADVISORY' ? 'warn' : 'bad');
    const fc = manifest.folder_counts || {};
    const tr = manifest.traceability || {};
    const ver = manifest.verification || {};
    const vc = ver.version_consistency || {};
    const checkOk = manifest.zip_integrity_verified === true;
    const vcLabel = vc.checked ? (vc.consistent ? ' · 版本一致' : ' · 版本漂移/异常') : '';
    const missing = Array.isArray(manifest.missing_checklist) ? manifest.missing_checklist : [];
    const dl = manifest.download_url
      ? `<a class="button primary" href="${esc(manifest.download_url)}" style="text-decoration:none">⬇ 下载交付包 (${esc(formatBytes(manifest.zip_bytes))})</a>`
      : '';
    const vBtn = manifest.verify_url
      ? `<button type="button" class="button" data-verify-delivery="${esc(manifest.verify_url)}">🔍 校验归档与版本一致性</button>`
      : '';
    return `
      <div class="dfm-summary-bar" style="flex-wrap:wrap;gap:8px">
        <span class="dfm-score-badge tone-${tone}">${esc(status)}</span>
        <div style="flex:1 1 240px">
          <strong>R6 交付包 ${esc(manifest.package_id)} · ${esc(manifest.project_name)} (${esc(manifest.revision || ('V' + (tr.version ?? '')))})</strong>
          <div class="note">${esc(manifest.readiness_label || '')}</div>
          <div class="note">
            STEP ${esc(fc['02_Neutral_STEP'] ?? 0)} · GB A3 PDF ${esc(fc['04_Drawings_PDF'] ?? 0)} ·
            BOM ${esc((manifest.bom_summary && manifest.bom_summary.total_line_items) ?? 0)} 项 ·
            DFM FAIL=${esc((manifest.dfm_summary && manifest.dfm_summary.total_fail) ?? 0)} / WARN=${esc((manifest.dfm_summary && manifest.dfm_summary.total_warn) ?? 0)} ·
            归档自检：<strong>${checkOk ? `通过 (${esc(ver.verified_files ?? 0)}/${esc(ver.total_manifest_files ?? 0)})${esc(vcLabel)}` : '异常'}</strong>
          </div>
          ${missing.length ? `<div class="note" style="color:#b45309">复核提示：${missing.map(esc).join('；')}</div>` : ''}
        </div>
        <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap">${dl}${vBtn}</div>
      </div>
    `;
  }

  function renderProjectDeliveriesHtml(deliveries) {
    const list = Array.isArray(deliveries) ? deliveries : [];
    if (!list.length) return '';
    const rows = list.slice(0, 6).map((d) => {
      const tone = d.readiness_status === 'READY_FOR_MANUFACTURING' ? 'ok'
        : (d.readiness_status === 'READY_WITH_ADVISORY' ? 'warn' : 'bad');
      const dl = d.download_url ? `<a class="text-link" href="${esc(d.download_url)}">下载 ZIP</a>` : '';
      const vf = d.verify_url ? `<button type="button" class="text-link" data-verify-delivery="${esc(d.verify_url)}" style="margin-left:6px">自检</button>` : '';
      return `<tr>
        <td><code>V${esc(d.version ?? '-')}</code></td>
        <td><code>${esc(d.package_id || '-')}</code></td>
        <td><span class="case-pill tone-${tone}">${esc(d.readiness_status || '-')}</span></td>
        <td>${esc(formatBytes(d.zip_bytes))}</td>
        <td>${dl}${vf}</td>
      </tr>`;
    }).join('');
    return `
      <div class="note" style="margin-top:6px"><strong>本项目历史交付记录（最新 ${list.length} 份）：</strong></div>
      <table class="case-table" style="margin-top:4px;font-size:12px">
        <thead><tr><th>版本</th><th>交付包号</th><th>就绪度</th><th>体积</th><th>操作</th></tr></thead>
        <tbody>${rows}</tbody>
      </table>
    `;
  }

  function versionDiff(a, b) {
    const changes = [];
    const compare = (path, oldVal, newVal) => {
      if (oldVal === newVal) return;
      if (oldVal && newVal && typeof oldVal === 'object' && typeof newVal === 'object'
          && Array.isArray(oldVal) === Array.isArray(newVal)) {
        const keys = new Set([...Object.keys(oldVal), ...Object.keys(newVal)]);
        for (const k of keys) compare(path ? path + '.' + k : k, oldVal[k], newVal[k]);
      } else changes.push({ path, before: oldVal, after: newVal });
    };
    const indexed = (item) => {
      const { features, ...params } = item.instruction;
      if (Array.isArray(features) && features.every(f => f.id) && new Set(features.map(f => f.id)).size === features.length) {
        params['特征顺序'] = features.map(f => f.id).join(' → ');
        params['特征'] = Object.fromEntries(features.map(f => [f.id, f]));
      } else params.features = features;
      return { '需求': item.requirements_text, '参数': params, '体积 mm³': item.volume_mm3,
        '外形 mm': item.dims_mm, '状态': versionLabels[item.status] || item.status };
    };
    compare('', indexed(a), indexed(b));
    return changes;
  }

  function mountVersions(doc, fetchFn, deps, onProjectsChanged) {
    const $ = id => doc.getElementById(id);
    const project = $('versionProject');
    if (!project) return null;
    const from = $('versionFrom'), to = $('versionTo'), note = $('versionNote');
    let current = '', parent = null, rows = [], projects = [], generation = 0, busy = false;
    const message = text => { $('versionStatus').textContent = text; };
    const archived = () => projects.find(p => p.project_id === current)?.status === 'archived';
    const context = () => !current || archived() ? null : {
      project_id: current, parent_version: parent, version_note: note.value.trim(), save_version: true,
    };
    const base = () => '/api/workbench/projects/' + encodeURIComponent(current) + '/versions';
    const request = async (url, data, method = 'POST') => {
      const res = await fetchFn(url, data ? {
        method, headers: { 'Content-Type': 'application/json', 'X-AIMR-Versions': '1' },
        body: JSON.stringify(data),
      } : {});
      const result = await res.json();
      if (!res.ok) throw new Error(typeof result.detail === 'string' ? result.detail : '版本操作失败，请核对输入。');
      return result;
    };
    function renderTarget() {
      $('versionDiff').replaceChildren();
      const row = rows.find(r => r.version === Number(to.value));
      $('versionStep').hidden = !row?.step_sha256;
      $('versionStep').removeAttribute('href');
      const deliverBtn = $('versionDeliver');
      if (deliverBtn) {
        deliverBtn.hidden = !row?.step_sha256;
        deliverBtn.disabled = !row?.step_sha256 || row.status === 'DAMAGED';
      }
      if (!row) return;
      $('versionRestore').disabled = row.status === 'DAMAGED';
      if (row.step_sha256) $('versionStep').href = base() + '/' + row.version + '/step';
      $('versionMeta').textContent = [
        row.created_at ? new Date(row.created_at).toLocaleString('zh-CN') : '',
        row.parent ? '源自 V' + row.parent : '', versionLabels[row.status],
        row.features == null ? '' : row.features + ' 个特征', row.note,
        row.volume_mm3 == null ? '' : row.volume_mm3 + ' mm³',
        row.step_sha256 ? 'STEP ' + row.step_sha256.slice(0, 12) : '',
      ].filter(Boolean).join(' · ');
    }
    function render(before) {
      $('versionBadge').textContent = current ? ' · ' + project.selectedOptions[0].textContent +
        (parent ? ' · 基于 V' + parent : '') : '';
      $('versionHistory').hidden = !rows.length;
      $('versionSave').disabled = !current || archived();
      $('versionActivate').hidden = !archived();
      const options = rows.map(r => `<option value="${Number(r.version)}">V${Number(r.version)} · ${esc(r.name)} · ${esc(versionLabels[r.status])}</option>`).join('');
      for (const el of [from, to]) {
        const previous = el.value;
        el.innerHTML = options;
        if (before && previous) el.value = previous;
      }
      if (!before && rows.length > 1) from.value = String(rows[0].parent || rows[1].version);
      if (!from.value && rows.length) from.value = String(rows[rows.length - 1].version);
      renderTarget();
    }
    async function history(before = null) {
      const ticket = ++generation;
      if (!before) {
        rows = [];
        render(false);
        const dbox = $('versionDeliveryBox');
        if (dbox) { dbox.hidden = true; dbox.innerHTML = ''; }
      }
      if (!current) { message('选择已有项目，或在这里新建项目。'); return; }
      const reply = await request(base() + (before ? '?before=' + before : ''));
      if (ticket !== generation) return;
      rows = rows.concat(reply.versions);
      $('versionOlder').hidden = reply.versions.length < 50;
      render(before);
      if (!before) loadProjectDeliveries(null).catch(() => {});
      message(archived() ? '归档项目只读。恢复项目后可以续建。' :
        rows.length ? '载入目标版后可在特征树改参，保存时新增版本。' : '项目还没有版本。');
    }
    async function refresh(id = current) {
      const ticket = ++generation;
      const data = await request('/api/workbench/projects?status=all&limit=500');
      if (ticket !== generation) return;
      projects = data.projects;
      project.innerHTML = '<option value="">不记录项目版本</option>' + projects.map(p =>
        `<option value="${esc(p.project_id)}">${p.status === 'archived' ? '归档 · ' : ''}${esc(p.name)}</option>`).join('');
      project.value = id;
      if (current !== project.value) { parent = null; note.value = ''; }
      current = project.value;
      await history();
    }
    async function built(data) {
      if (data.version_error) { message('建模已完成，版本未保存。' + data.version_error); return; }
      const row = data.design_version;
      if (!row || row.project_id !== current) return;
      parent = row.version;
      if (note.value.trim() === row.note) note.value = '';
      try {
        await history();
        if (row.project_id === current) message('已保存 V' + row.version + ' · ' + versionLabels[row.status]);
      } catch (err) { message('已保存，列表刷新失败。' + err.message); }
    }
    function run(fn) {
      return async () => {
        if (busy || (deps.canEdit && !deps.canEdit())) { message('请等待当前操作完成。'); return; }
        busy = true;
        project.disabled = true;
        try { await fn(); } catch (err) { message(err.message || String(err)); }
        finally { busy = false; project.disabled = false; }
      };
    }
    project.addEventListener('change', () => {
      if (busy || (deps.canEdit && !deps.canEdit())) { project.value = current; return; }
      current = project.value;
      parent = null;
      note.value = '';
      history().catch(err => message(err.message));
    });
    const click = (id, fn) => $(id).addEventListener('click', run(fn));
    click('versionRefresh', () => refresh());
    click('versionNew', async () => {
      const box = $('versionCreateBox');
      box.hidden = !box.hidden;
      if (!box.hidden) $('versionName').focus();
    });
    click('versionCreate', async () => {
      const name = $('versionName').value.trim();
      if (!name) throw new Error('请填写项目名称。');
      const row = await request('/api/workbench/projects', { name });
      $('versionName').value = '';
      $('versionCreateBox').hidden = true;
      await refresh(row.project_id);
      onProjectsChanged();
    });
    click('versionActivate', async () => {
      await request('/api/workbench/projects/' + encodeURIComponent(current), {status: 'active'}, 'PATCH');
      await refresh();
      onProjectsChanged();
    });
    click('versionOlder', () => history(rows[rows.length - 1].version));
    click('versionSave', async () => {
      if (!context()) return;
      let instruction;
      try { instruction = JSON.parse($('instr').value); }
      catch { throw new Error('请先载入有效的特征树。'); }
      const row = await request(base(), {
        instruction, requirements_text: $('nl').value, parent_version: parent, version_note: note.value.trim(),
      });
      await built({ design_version: row });
    });
    to.addEventListener('change', renderTarget);
    from.addEventListener('change', renderTarget);
    click('versionCompare', async () => {
      const a = from.value, b = to.value, ticket = generation;
      if (!a || !b || a === b) { message('请选择两个不同版本。'); return; }
      const [left, right] = await Promise.all([a, b].map(n => request(base() + '/' + n)));
      if (ticket !== generation || from.value !== a || to.value !== b) return;
      const changes = versionDiff(left, right);
      message(`V${a} → V${b} · ${changes.length} 项差异`);
      const labels = { depth: '深度', diameter: '直径', angle: '角度', w: '宽度', h: '高度', radius: '半径' };
      const displayPath = path => path.split('.').map(key => Object.hasOwn(labels, key) ? labels[key] : key).join(' / ');
      const cell = v => esc(v === undefined ? '—' : typeof v === 'string' ? v : JSON.stringify(v));
      $('versionDiff').innerHTML = changes.length ? `<table style="width:100%;text-align:left;overflow-wrap:anywhere">
        <thead><tr><th>参数</th><th>V${Number(a)}</th><th>V${Number(b)}</th></tr></thead>
        <tbody>${changes.slice(0, 200).map(c => `<tr><td>${esc(displayPath(c.path))}</td><td>${cell(c.before)}</td><td>${cell(c.after)}</td></tr>`).join('')}</tbody>
        </table>${changes.length > 200 ? '仅展示前 200 项。' : ''}` : '参数和验收摘要相同。';
    });
    click('versionRestore', async () => {
      const target = to.value, ticket = generation;
      const data = await request(base() + '/' + target);
      if (ticket !== generation || to.value !== target || (deps.canEdit && !deps.canEdit())) return;
      if (($('instr').value.trim() || $('nl').value.trim()) &&
          !window.confirm('载入 V' + target + ' 会替换当前特征树和需求并清除参考图。未保存的编辑将丢失，继续吗？')) return;
      deps.restoreVersion(data);
      parent = data.version;
      note.value = '';
      render(true);
      message('已载入 V' + target + '。修改特征参数后保存或重新建模，原版仍保留。');
    });
    const bindVerifyButtons = (container) => {
      if (!container) return;
      for (const btn of container.querySelectorAll('[data-verify-delivery]')) {
        btn.addEventListener('click', run(async () => {
          const url = btn.getAttribute('data-verify-delivery');
          if (!url) return;
          message('正在重开归档 ZIP 核验 CRC-32 与逐文件 SHA-256…');
          const res = await request(url);
          message(res.ok
            ? `归档核验通过：${res.verified_files}/${res.total_manifest_files} 文件 SHA-256 与 STEP/PDF 头完整（${String(res.zip_sha256 || '').slice(0, 12)}）。`
            : `归档核验发现异常：${(res.issues || []).join('；')}`);
        }));
      }
    };
    async function loadProjectDeliveries(latestManifest) {
      const box = $('versionDeliveryBox');
      if (!box || !current) return;
      let list = [];
      try {
        const res = await request('/api/workbench/projects/' + encodeURIComponent(current) + '/deliveries');
        list = Array.isArray(res.deliveries) ? res.deliveries : [];
      } catch {
        list = [];
      }
      const html = (latestManifest ? renderVersionDeliveryHtml(latestManifest) : '') + renderProjectDeliveriesHtml(list);
      box.hidden = !html;
      box.innerHTML = html;
      bindVerifyButtons(box);
    }
    if ($('versionDeliver')) {
      click('versionDeliver', async () => {
        const target = to.value;
        if (!current || !target) throw new Error('请先选择带 STEP 实体的目标版本。');
        message(`正在执行 V${target} 工程交付闭环（GB A3 PDF + B-rep DFM + EBOM + 归档自校验）…`);
        const manifest = await request(base() + '/' + target + '/deliver', {
          auto_generate_drawings: true,
          run_step_brep_dfm: true,
        });
        await loadProjectDeliveries(manifest);
        onProjectsChanged();
        message(`V${target} 工程交付包 ${manifest.package_id} 已生成（${manifest.readiness_status} · 归档自检${manifest.zip_integrity_verified ? '通过' : '异常'}）。`);
      });
    }
    $('designVersions').addEventListener('toggle', () => {
      if ($('designVersions').open && !busy) refresh().catch(err => message(err.message));
    });
    return { context, refresh, built, loadProjectDeliveries, getProject: () => current };
  }

  function mountProjectWorkspace(deps = {}) {
    const doc = deps.document || (typeof document !== 'undefined' ? document : null);
    const fetchFn = deps.fetch || (typeof fetch === 'function' ? fetch.bind(globalThis) : null);
    const onStepSelected = deps.onStepSelected || null;
    if (!doc || !fetchFn) return null;
    const $ = (id) => doc.getElementById(id);

    const versions = mountVersions(doc, fetchFn, deps, () => loadProjects());
    let activeProjectId = null;
    let cachedArtifacts = { step: [], dxf: [], scan_dir: [], pdf_drawing: [], release_zip: [] };

    async function loadStorageInfo() {
      const box = $('projStorageInfoBox');
      try {
        const resp = await fetchFn('/api/workbench/storage-info');
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
        if (box) box.innerHTML = renderStorageSummaryHtml(data);
        return data;
      } catch (err) {
        if (box) box.innerHTML = `<p class="note">存储信息读取失败：${esc(err.message || err)}</p>`;
        return null;
      }
    }

    async function loadProjects() {
      const q = ($('projSearchInput')?.value || '').trim();
      const statusEl = $('projWorkspaceStatus');
      const listEl = $('projListBox');
      try {
        const url = `/api/workbench/projects${q ? `?q=${encodeURIComponent(q)}` : ''}`;
        const resp = await fetchFn(url);
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
        const projects = Array.isArray(data.projects) ? data.projects : [];
        if (listEl) {
          listEl.innerHTML = renderProjectListHtml(projects, activeProjectId);
          for (const btn of listEl.querySelectorAll('[data-proj-filter]')) {
            btn.addEventListener('click', () => {
              const pid = btn.getAttribute('data-proj-filter');
              activeProjectId = activeProjectId === pid ? null : pid;
              loadProjects();
              refreshArtifactPickers();
            });
          }
          for (const btn of listEl.querySelectorAll('[data-proj-delete]')) {
            btn.addEventListener('click', () => deleteProject(btn.getAttribute('data-proj-delete')));
          }
        }
        if (statusEl) {
          statusEl.textContent = activeProjectId
            ? `已按项目 ${activeProjectId} 过滤下拉产物选择器（共 ${projects.length} 个项目）。`
            : `本地项目库已就绪（共 ${projects.length} 个项目）。`;
        }
        return projects;
      } catch (err) {
        if (statusEl) statusEl.textContent = `项目列表读取失败：${err.message || err}`;
        return [];
      }
    }

    async function createProject() {
      const name = ($('projNameInput')?.value || '').trim();
      const processType = $('projProcessSelect')?.value || 'cnc_machining';
      const tagsRaw = ($('projTagsInput')?.value || '').trim();
      const description = ($('projDescInput')?.value || '').trim();
      const statusEl = $('projWorkspaceStatus');
      if (!name) {
        if (statusEl) statusEl.textContent = '请先填写项目名称（例如：减速器输入轴组件）。';
        return null;
      }
      if (statusEl) statusEl.textContent = `正在创建项目「${name}」…`;
      try {
        const resp = await fetchFn('/api/workbench/projects', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            name,
            process_type: processType,
            tags: tagsRaw ? tagsRaw.split(/[,，;；]+/).map((s) => s.trim()).filter(Boolean) : [],
            description,
          }),
        });
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
        if ($('projNameInput')) $('projNameInput').value = '';
        if ($('projTagsInput')) $('projTagsInput').value = '';
        if ($('projDescInput')) $('projDescInput').value = '';
        if (statusEl) statusEl.textContent = `项目「${data.name}」（${data.project_id}）已存入本地 SQLite 项目库。`;
        await loadProjects();
        await loadStorageInfo();
        return data;
      } catch (err) {
        if (statusEl) statusEl.textContent = `创建项目失败：${err.message || err}`;
        return null;
      }
    }

    async function deleteProject(projectId) {
      if (!projectId) return false;
      const statusEl = $('projWorkspaceStatus');
      try {
        const resp = await fetchFn(`/api/workbench/projects/${encodeURIComponent(projectId)}`, {
          method: 'DELETE',
        });
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
        if (activeProjectId === projectId) activeProjectId = null;
        if (versions?.getProject() === projectId) await versions.refresh('');
        if (statusEl) statusEl.textContent = data.archived ? '项目含历史版本，已转为归档，可在工坊恢复。' : `已移除项目档案 ${projectId}（磁盘上的 CAD 文件不受影响）。`;
        await loadProjects();
        await loadStorageInfo();
        await refreshArtifactPickers();
        return true;
      } catch (err) {
        if (statusEl) statusEl.textContent = `删除项目失败：${err.message || err}`;
        return false;
      }
    }

    async function syncArtifacts() {
      const statusEl = $('projWorkspaceStatus');
      if (statusEl) statusEl.textContent = '正在扫描 output/ 目录并同步 SQLite 产物索引…';
      try {
        const resp = await fetchFn('/api/workbench/projects/sync-artifacts', { method: 'POST' });
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
        const c = data.counts_by_kind || {};
        if (statusEl) {
          statusEl.textContent = `同步完成：共索引 ${data.total_artifacts} 项（STEP ${c.step || 0} / DXF ${c.dxf || 0} / PDF ${c.pdf_drawing || 0} / 目录 ${c.scan_dir || 0}），已更新全站下拉文件选择器！`;
        }
        await loadStorageInfo();
        await refreshArtifactPickers();
        return data;
      } catch (err) {
        if (statusEl) statusEl.textContent = `产物同步失败：${err.message || err}`;
        return null;
      }
    }

    async function refreshArtifactPickers() {
      const pidParam = activeProjectId ? `&project_id=${encodeURIComponent(activeProjectId)}` : '';
      try {
        const resp = await fetchFn(`/api/workbench/artifacts?limit=200${pidParam}`);
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
        const all = Array.isArray(data.artifacts) ? data.artifacts : [];
        const steps = all.filter((a) => a.kind === 'step');
        const dxfs = all.filter((a) => a.kind === 'dxf');
        const scanDirs = all.filter((a) => a.kind === 'scan_dir');
        const pdfs = all.filter((a) => a.kind === 'pdf_drawing');
        const zips = all.filter((a) => a.kind === 'release_zip');
        cachedArtifacts = { step: steps, dxf: dxfs, scan_dir: scanDirs, pdf_drawing: pdfs, release_zip: zips };

        populatePickerSelect($('occPreviewStepSelect'), steps, `-- 快速选择 STEP 模型 (${steps.length}) --`);
        populatePickerSelect($('caseDfmStepSelect'), steps, `-- 从本地库选 STEP 扫描 (${steps.length}) --`);
        populatePickerSelect($('gdtStepSelect'), steps, `-- 选 STEP 投影三视图 (${steps.length}) --`);
        populatePickerSelect($('gdtDxfSelect'), dxfs, `-- 选钣金 1:1 DXF (${dxfs.length}) --`);
        populatePickerSelect($('relScanDirSelect'), scanDirs, `-- 选项目/模型目录打包 (${scanDirs.length}) --`);
        return cachedArtifacts;
      } catch {
        return cachedArtifacts;
      }
    }

    async function exportDiagnosticBundle() {
      const statusEl = $('projWorkspaceStatus');
      const boxEl = $('projDiagResultBox');
      if (statusEl) statusEl.textContent = '正在执行零 COM 环境自检、日志隐私脱敏并打包诊断 ZIP…';
      try {
        const resp = await fetchFn('/api/workbench/diagnostics/export', { method: 'POST' });
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
        if (boxEl) {
          boxEl.hidden = false;
          boxEl.innerHTML = renderDiagnosticResultHtml(data);
        }
        if (statusEl) {
          statusEl.textContent = `脱敏诊断包 ${data.diagnostic_id} 已就绪（共自动脱敏 ${data.redactions_applied} 处敏感信息，可直接附在 GitHub Issue 中排查问题）。`;
        }
        return data;
      } catch (err) {
        if (statusEl) statusEl.textContent = `诊断包导出失败：${err.message || err}`;
        return null;
      }
    }

    // Bind dropdown pickers -> target inputs cleanly (zero manual typing!)
    function bindPicker(selectId, inputId, extraCb) {
      const sel = $(selectId);
      if (!sel) return;
      sel.addEventListener('change', () => {
        const val = String(sel.value || '').trim();
        if (!val) return;
        const inp = $(inputId);
        if (inp) inp.value = val;
        if (typeof extraCb === 'function') extraCb(val);
      });
    }

    bindPicker('occPreviewStepSelect', 'occPreviewStepInput', (val) => {
      if (typeof onStepSelected === 'function') onStepSelected(val);
    });
    bindPicker('caseDfmStepSelect', 'caseDfmStepPath');
    bindPicker('gdtStepSelect', 'gdtStepPathInput');
    bindPicker('gdtDxfSelect', 'gdtDxfPathInput');
    bindPicker('relScanDirSelect', 'relScanDir');

    $('projCreateBtn')?.addEventListener('click', () => createProject());
    $('projSearchBtn')?.addEventListener('click', () => loadProjects());
    $('projSyncArtifactsBtn')?.addEventListener('click', () => syncArtifacts());
    $('projExportDiagBtn')?.addEventListener('click', () => exportDiagnosticBundle());
    $('projSearchInput')?.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        e.preventDefault();
        loadProjects();
      }
    });

    // Initial hydration (non-blocking in browser; tests can await explicit methods)
    if (deps.autoLoad !== false) {
      loadStorageInfo();
      loadProjects();
      refreshArtifactPickers();
    }

    return {
      versions,
      loadStorageInfo,
      loadProjects,
      createProject,
      deleteProject,
      syncArtifacts,
      refreshArtifactPickers,
      exportDiagnosticBundle,
      getCachedArtifacts: () => cachedArtifacts,
      getActiveProjectId: () => activeProjectId,
    };
  }

  return {
    PROCESS_LABELS,
    formatBytes,
    renderStorageSummaryHtml,
    renderProjectListHtml,
    renderDiagnosticResultHtml,
    buildSelectOptionsHtml,
    populatePickerSelect,
    renderVersionDeliveryHtml,
    renderProjectDeliveriesHtml,
    versionDiff,
    mountProjectWorkspace,
  };
});
