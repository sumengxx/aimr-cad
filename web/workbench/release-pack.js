/* Real COTS GB Standard Parts & 1-Click Factory Release 6-Folder Package UI Module (v3.8.0)
 * UMD-compatible for both browser workbench and Node UI verification tests.
 */
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) {
    module.exports = api;
  }
  if (root) {
    root.workbenchReleasePack = api;
  }
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  function esc(s) {
    return String(s ?? '').replace(/[&<>"']/g, (c) => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
    }[c]));
  }

  function readinessTone(status) {
    if (status === 'READY_FOR_MANUFACTURING') return 'ok';
    if (status === 'READY_WITH_ADVISORY') return 'warn';
    return 'bad';
  }

  function formatBytes(n) {
    const v = Number(n || 0);
    if (v >= 1024 * 1024) return `${(v / (1024 * 1024)).toFixed(2)} MB`;
    if (v >= 1024) return `${(v / 1024).toFixed(1)} KB`;
    return `${v} B`;
  }

  function renderCotsPreviewHtml(part) {
    if (!part || typeof part !== 'object') {
      return '<p class="note">暂无标准件数据。</p>';
    }
    const dims = part.dimensions_mm || {};
    const dimText = Object.entries(dims)
      .filter(([, v]) => v !== null && v !== undefined && typeof v !== 'object')
      .map(([k, v]) => `${k}=${v}`)
      .join(' · ');
    return `
      <div class="dfm-summary-bar" style="margin-top:8px">
        <span class="dfm-score-badge tone-ok">${esc(part.standard || 'GB/T')}</span>
        <div>
          <strong>${esc(part.name)} · SKU: <code>${esc(part.sku)}</code></strong>
          <div class="note">材料: ${esc(part.material)} · 表面: ${esc(part.surface_finish)} · 单重: <strong>${esc(part.unit_mass_kg)} kg</strong></div>
          <div class="note">关键尺寸 (mm): ${esc(dimText || '-')}</div>
        </div>
      </div>
    `;
  }

  function renderReleaseSummaryHtml(manifest) {
    if (!manifest || typeof manifest !== 'object') {
      return '<p class="note">暂无工厂发布包结果。</p>';
    }
    const tone = readinessTone(manifest.readiness_status);
    const fc = manifest.folder_counts || {};
    const bs = manifest.bom_summary || (manifest.bom && manifest.bom.summary) || {};
    const bomItems = (manifest.bom && Array.isArray(manifest.bom.items)) ? manifest.bom.items : [];
    const missing = Array.isArray(manifest.missing_checklist) ? manifest.missing_checklist : [];

    const rowsHtml = bomItems.map((it) => `
      <tr>
        <td>${esc(it.item_no)}</td>
        <td><code>${esc(it.drawing_no)}</code></td>
        <td><strong>${esc(it.name)}</strong><br><small>${esc(it.spec_or_standard)}</small></td>
        <td><span class="case-pill tone-${it.is_purchased ? 'info' : 'ok'}">${esc(it.category)}</span></td>
        <td>${esc(it.qty)}</td>
        <td>${esc(it.material)}<br><small>${esc(it.process)}</small></td>
        <td>${esc(Number(it.total_mass_kg || 0).toFixed(4))} kg</td>
      </tr>
    `).join('');

    const missingHtml = missing.length
      ? `<div class="note" style="margin-top:6px;color:#b45309"><strong>下发提醒：</strong>${missing.map(esc).join('；')}</div>`
      : '';

    const dlBtn = manifest.download_url
      ? `<a class="button" href="${esc(manifest.download_url)}" style="text-decoration:none;margin-left:auto">⬇ 下载工厂发布包 (${esc(formatBytes(manifest.zip_bytes))})</a>`
      : '';
    const integrityText = manifest.zip_integrity_verified === true
      ? ` · ZIP 自检通过 (${esc((manifest.verification && manifest.verification.verified_files) ?? 0)} 文件)`
      : (manifest.zip_integrity_verified === false ? ' · ZIP 自检异常' : '');
    const traceVer = manifest.traceability && manifest.traceability.version
      ? ` · 溯源 V${esc(manifest.traceability.version)}`
      : '';

    return `
      <div class="dfm-summary-bar">
        <span class="dfm-score-badge tone-${tone}">${esc(manifest.readiness_status)}</span>
        <div>
          <strong>${esc(manifest.project_name)} (${esc(manifest.revision)}) · ${esc(manifest.readiness_label)}</strong>
          <div class="note">包编号: <code>${esc(manifest.package_id)}</code> · SHA-256: <code>${esc(String(manifest.zip_sha256 || '').slice(0, 16))}…</code>${traceVer}${integrityText} · sw_solver_calls=0</div>
        </div>
        ${dlBtn}
      </div>
      <div class="dfm-metrics-grid">
        <div class="dfm-metric"><span>01 原生 CAD</span><strong>${esc(fc['01_Native_CAD'] ?? 0)} 个</strong></div>
        <div class="dfm-metric"><span>02 通用 STEP</span><strong>${esc(fc['02_Neutral_STEP'] ?? 0)} 个</strong></div>
        <div class="dfm-metric"><span>03 激光 DXF</span><strong>${esc(fc['03_Laser_DXF'] ?? 0)} 个</strong></div>
        <div class="dfm-metric"><span>04 生产 PDF</span><strong>${esc(fc['04_Drawings_PDF'] ?? 0)} 个</strong></div>
        <div class="dfm-metric"><span>EBOM 汇总</span><strong>${esc(bs.custom_part_types ?? 0)} 自制 / ${esc(bs.cots_part_types ?? 0)} 标准件 · ${esc(Number(bs.total_mass_kg || 0).toFixed(3))} kg</strong></div>
      </div>
      ${missingHtml}
      ${bomItems.length ? `
        <table class="case-table dfm-table" style="margin-top:8px">
          <thead>
            <tr><th>#</th><th>图号 / 采购 SKU</th><th>物料名称 / 规格</th><th>类别</th><th>数量</th><th>材料 / 工艺</th><th>总重</th></tr>
          </thead>
          <tbody>${rowsHtml}</tbody>
        </table>
      ` : ''}
    `;
  }

  function mountReleasePanel(deps = {}) {
    const doc = deps.document || (typeof document !== 'undefined' ? document : null);
    const fetchFn = deps.fetch || (typeof fetch === 'function' ? fetch.bind(globalThis) : null);
    const loadIntoWorkshop = deps.loadIntoWorkshop || null;
    if (!doc || !fetchFn) return null;
    const $ = (id) => doc.getElementById(id);

    let lastCotsPart = null;
    const queuedCots = [];

    function renderCotsQueue() {
      const el = $('relCotsQueue');
      if (!el) return;
      if (!queuedCots.length) {
        el.textContent = '已加入发布包 BOM 的标准件：暂无（可点上方「加入发布 BOM」添加外购紧固件/轴承/平键）';
        return;
      }
      el.innerHTML = '已加入发布包 BOM 的标准件：' + queuedCots.map((it, i) =>
        `<span class="case-pill tone-info" style="margin-right:4px">${esc(it.sku)} ×${esc(it.qty)}</span>`
      ).join('') + ` <button type="button" class="text-link" id="relClearCotsBtn">清空</button>`;
      $('relClearCotsBtn')?.addEventListener('click', () => {
        queuedCots.length = 0;
        renderCotsQueue();
      });
    }

    async function previewCotsPart() {
      const family = $('cotsFamilySelect')?.value || 'socket_head_cap_screw';
      const spec = ($('cotsSpecInput')?.value || 'M8').trim();
      const lenRaw = ($('cotsLengthInput')?.value || '').trim();
      const statusEl = $('cotsStatus');
      const boxEl = $('cotsPreviewBox');
      if (statusEl) statusEl.textContent = `正在查表生成 ${family} (${spec})…`;
      try {
        const resp = await fetchFn('/api/workbench/cots-part', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            family,
            spec,
            length_mm: lenRaw ? Number(lenRaw) : null,
          }),
        });
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
        lastCotsPart = data;
        if (boxEl) {
          boxEl.hidden = false;
          boxEl.innerHTML = renderCotsPreviewHtml(data);
        }
        if (statusEl) statusEl.textContent = `已生成 ${data.sku}（单重 ${data.unit_mass_kg} kg），可载入建模车间或加入工厂发布 BOM。`;
        return data;
      } catch (err) {
        if (statusEl) statusEl.textContent = `标准件生成失败：${err.message || err}`;
        return null;
      }
    }

    function addLastCotsToBom() {
      if (!lastCotsPart) {
        if ($('cotsStatus')) $('cotsStatus').textContent = '请先点击「查表生成标准件」再加入发布 BOM。';
        return;
      }
      const qty = Math.max(1, Number($('cotsQtyInput')?.value || 1));
      const lenRaw = ($('cotsLengthInput')?.value || '').trim();
      queuedCots.push({
        family: lastCotsPart.family,
        spec: lastCotsPart.spec,
        length_mm: lenRaw ? Number(lenRaw) : (lastCotsPart.dimensions_mm && lastCotsPart.dimensions_mm.L) || null,
        sku: lastCotsPart.sku,
        qty,
      });
      renderCotsQueue();
    }

    function sendLastCotsToWorkshop() {
      if (!lastCotsPart || !lastCotsPart.instruction_v2) {
        if ($('cotsStatus')) $('cotsStatus').textContent = '请先点击「查表生成标准件」。';
        return;
      }
      if (typeof loadIntoWorkshop === 'function') {
        loadIntoWorkshop(lastCotsPart.instruction_v2, `已载入 COTS 标准件 ${lastCotsPart.sku}（含 19 项自定义属性与材质）。`);
      }
    }

    async function buildReleasePackage() {
      const projectName = ($('relProjectName')?.value || 'AIMR_Factory_Release').trim();
      const revision = ($('relRevision')?.value || 'Rev.A').trim();
      const scanDir = ($('relScanDir')?.value || '').trim();
      const autoDrawings = Boolean($('relAutoDrawings')?.checked);
      const includeDxf = $('relIncludeDxf') ? Boolean($('relIncludeDxf').checked) : false;
      const includeAsmDrw = $('relIncludeAsmDrw') ? Boolean($('relIncludeAsmDrw').checked) : false;
      const dfmProc = $('caseDfmProcess')?.value || 'cnc_machining';
      const statusEl = $('relStatus');
      const boxEl = $('relResultBox');
      if (statusEl) statusEl.textContent = '正在扫描交付件、生成 EBOM/MBOM、执行 B-rep DFM 并打包 6 件套 ZIP…';
      try {
        const resp = await fetchFn('/api/workbench/release-package', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            project_name: projectName,
            revision,
            scan_dir: scanDir || null,
            cots_items: queuedCots.map(({ family, spec, length_mm, qty }) => ({ family, spec, length_mm, qty })),
            dfm_process: dfmProc,
            auto_generate_drawings: autoDrawings,
            ...(includeDxf ? { include_drawing_dxf: true } : {}),
            ...(includeAsmDrw ? { include_assembly_drawing: true } : {}),
          }),
        });
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
        if (boxEl) {
          boxEl.hidden = false;
          boxEl.innerHTML = renderReleaseSummaryHtml(data);
        }
        if (statusEl) statusEl.textContent = `工厂发布包 ${data.package_id} 打包完成（${data.readiness_label}）。`;
        if (typeof deps.onArtifactCreated === 'function') deps.onArtifactCreated(data);
        return data;
      } catch (err) {
        if (statusEl) statusEl.textContent = `工厂发布包生成失败：${err.message || err}`;
        return null;
      }
    }

    $('cotsGenerateBtn')?.addEventListener('click', () => previewCotsPart());
    $('cotsAddBomBtn')?.addEventListener('click', () => addLastCotsToBom());
    $('cotsLoadWorkshopBtn')?.addEventListener('click', () => sendLastCotsToWorkshop());
    $('relBuildZipBtn')?.addEventListener('click', () => buildReleasePackage());
    renderCotsQueue();

    return {
      previewCotsPart,
      addLastCotsToBom,
      sendLastCotsToWorkshop,
      buildReleasePackage,
      renderCotsPreviewHtml,
      renderReleaseSummaryHtml,
      getQueuedCots: () => queuedCots.slice(),
    };
  }

  return {
    readinessTone,
    formatBytes,
    renderCotsPreviewHtml,
    renderReleaseSummaryHtml,
    mountReleasePanel,
  };
});
