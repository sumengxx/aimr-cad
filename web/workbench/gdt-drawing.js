/* Shop-Floor Production Drawing & GB/T 1800.2 GD&T UI Module (v3.9.0)
 * UMD-compatible for both browser workbench and Node UI verification tests.
 */
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) {
    module.exports = api;
  }
  if (root) {
    root.workbenchGdtDrawing = api;
  }
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  function esc(s) {
    return String(s ?? '').replace(/[&<>"']/g, (c) => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
    }[c]));
  }

  function fitTone(fitType) {
    if (fitType === 'clearance') return 'ok';
    if (fitType === 'transition') return 'warn';
    return 'info';
  }

  function renderFitResultHtml(data) {
    if (!data || typeof data !== 'object') {
      return '<p class="note">暂无公差配合计算结果。</p>';
    }
    if (data.pair_code) {
      const tone = fitTone(data.fit_type);
      return `
        <div class="dfm-summary-bar" style="margin-top:8px">
          <span class="dfm-score-badge tone-${tone}">${esc(data.fit_type_zh)}</span>
          <div>
            <strong>${esc(data.pair_code)}</strong>
            <div class="note">孔：<code>${esc(data.hole?.callout)}</code> · 轴：<code>${esc(data.shaft?.callout)}</code></div>
            <div class="note">配合间隙/过盈范围：<strong>${esc(data.min_clearance_um)} μm ~ ${esc(data.max_clearance_um)} μm</strong>（${esc(data.standard)}）</div>
          </div>
        </div>
      `;
    }
    return `
      <div class="dfm-summary-bar" style="margin-top:8px">
        <span class="dfm-score-badge tone-ok">${esc(data.it_grade || 'GB/T 1800.2')}</span>
        <div>
          <strong>${esc(data.callout)}</strong>
          <div class="note">实测极限范围：${esc(data.min_limit_mm)} ~ ${esc(data.max_limit_mm)} mm · 公差带 ${esc(data.tolerance_um)} μm</div>
        </div>
      </div>
    `;
  }

  function renderDrawingReceiptHtml(rec) {
    if (!rec || typeof rec !== 'object') {
      return '<p class="note">暂无生产工程图回执。</p>';
    }
    const spec = rec.spec || {};
    const lay = rec.layout || {};
    const frames = Array.isArray(spec.gdt_frames) ? spec.gdt_frames : [];
    const kb = (Number(rec.pdf_bytes || 0) / 1024).toFixed(1);
    const dxfKb = (Number(rec.dxf_bytes || 0) / 1024).toFixed(1);
    const dlBtn = rec.download_url
      ? `<a class="button primary" href="${esc(rec.download_url)}" style="text-decoration:none;margin-left:auto">⬇ 下载 GB A3 矢量工程图 (${esc(kb)} KB)</a>`
      : '';
    const dxfBtn = rec.dxf_download_url
      ? `<a class="button" href="${esc(rec.dxf_download_url)}" style="text-decoration:none">⬇ 下载可编辑 CAD DXF (${esc(dxfKb)} KB)</a>`
      : '';
    const sec = rec.section_view || {};
    const secBadge = sec.enabled
      ? ` · 剖视图 ${sec.plane_label || 'A-A'} (${sec.section_area_mm2 ?? '-'} mm²)`
      : '';
    const gdtRows = frames.map((g) => `
      <tr>
        <td><code>${esc(g.frame_text)}</code></td>
        <td><strong>${esc(g.name_zh)}</strong></td>
        <td>${esc(g.target)}</td>
      </tr>
    `).join('');
    return `
      <div class="dfm-summary-bar">
        <span class="dfm-score-badge tone-ok">A3 ${esc(lay.scale_label || '1:1')} · 重叠=${esc(lay.overlap_count ?? 0)}</span>
        <div>
          <strong>${esc(spec.drawing_no)} · ${esc(spec.part_name)}</strong>
          <div class="note">材料: ${esc(spec.material)} · 粗糙度: ${esc(spec.roughness?.summary_callout || '-')} · STEP 投影边: ${esc(rec.step_wireframe_edges ?? 0)} 条${esc(secBadge)}</div>
        </div>
        ${dlBtn}
        ${dxfBtn}
      </div>
      ${gdtRows ? `
        <table class="case-table dfm-table" style="margin-top:8px">
          <thead><tr><th>ISO 1101 形位公差框格</th><th>公差项目</th><th>受控要素</th></tr></thead>
          <tbody>${gdtRows}</tbody>
        </table>
      ` : ''}
    `;
  }

  function mountGdtDrawingPanel(deps = {}) {
    const doc = deps.document || (typeof document !== 'undefined' ? document : null);
    const fetchFn = deps.fetch || (typeof fetch === 'function' ? fetch.bind(globalThis) : null);
    if (!doc || !fetchFn) return null;
    const $ = (id) => doc.getElementById(id);

    async function calcFit() {
      const nominal = Number($('gdtNominalInput')?.value || 55);
      const holeFit = ($('gdtHoleFitSelect')?.value || 'H7').trim();
      const shaftFit = ($('gdtShaftFitSelect')?.value || 'm6').trim();
      const statusEl = $('gdtFitStatus');
      const boxEl = $('gdtFitResultBox');
      if (statusEl) statusEl.textContent = `正在按 GB/T 1800.2 查表 Ø${nominal} ${holeFit}/${shaftFit}…`;
      try {
        const resp = await fetchFn('/api/workbench/gdt-fit', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ nominal_mm: nominal, hole_fit: holeFit, shaft_fit: shaftFit }),
        });
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
        if (boxEl) {
          boxEl.hidden = false;
          boxEl.innerHTML = renderFitResultHtml(data);
        }
        if (statusEl) statusEl.textContent = `查表完成：${data.pair_code || data.callout}（${data.fit_type_zh || data.it_grade}）。`;
        return data;
      } catch (err) {
        if (statusEl) statusEl.textContent = `公差查表失败：${err.message || err}`;
        return null;
      }
    }

    async function generateDrawing() {
      const partName = ($('gdtPartNameInput')?.value || 'Stepped_Shaft').trim();
      const drawingNo = ($('gdtDrawingNoInput')?.value || 'AIMR-P01').trim();
      const partType = $('gdtPartTypeSelect')?.value || 'auto';
      const material = ($('gdtMaterialInput')?.value || '45 钢 (GB/T 699)').trim();
      const stepPath = ($('gdtStepPathInput')?.value || '').trim();
      const dxfPath = ($('gdtDxfPathInput')?.value || '').trim();
      const includeSection = $('gdtIncludeSectionCheck') ? Boolean($('gdtIncludeSectionCheck').checked) : true;
      const exportDxf = $('gdtExportDxfCheck') ? Boolean($('gdtExportDxfCheck').checked) : true;
      const statusEl = $('gdtDrwStatus');
      const boxEl = $('gdtDrwResultBox');
      if (statusEl) statusEl.textContent = '正在投影 STEP 三视图、切片 A-A 剖视图并生成 GB/T A3 矢量 PDF 与可编辑 CAD DXF（零 COM）…';
      try {
        const resp = await fetchFn('/api/workbench/production-drawing', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            part_name: partName,
            drawing_no: drawingNo,
            part_type: partType,
            material,
            step_path: stepPath || null,
            flat_dxf_path: dxfPath || null,
            include_section_view: includeSection,
            export_dxf: exportDxf,
          }),
        });
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
        if (boxEl) {
          boxEl.hidden = false;
          boxEl.innerHTML = renderDrawingReceiptHtml(data);
        }
        if (statusEl) statusEl.textContent = `GB A3 生产工程图 ${data.drawing_id} 已生成（重叠数=${data.layout?.overlap_count ?? 0}）。`;
        if (typeof deps.onArtifactCreated === 'function') deps.onArtifactCreated(data);
        return data;
      } catch (err) {
        if (statusEl) statusEl.textContent = `生产工程图生成失败：${err.message || err}`;
        return null;
      }
    }

    $('gdtCalcFitBtn')?.addEventListener('click', () => calcFit());
    $('gdtGenDrwBtn')?.addEventListener('click', () => generateDrawing());
    return { calcFit, generateDrawing, renderFitResultHtml, renderDrawingReceiptHtml };
  }

  return {
    fitTone,
    renderFitResultHtml,
    renderDrawingReceiptHtml,
    mountGdtDrawingPanel,
  };
});
